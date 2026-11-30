from __future__ import annotations

import json
import urllib.parse
import urllib.request
from collections import OrderedDict
from collections.abc import Mapping
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import contextmanager, suppress
from copy import deepcopy
from hashlib import sha256
from threading import Lock
from time import monotonic
from time import monotonic as _metadata_clock

from ollama_provider.transport import (
    HTTP_MAX_RESPONSE_BYTES as OLLAMA_MAX_RESPONSE_BYTES,
)
from ollama_provider.transport import (
    HTTP_UNIFIED_MAX_INPUT_BYTES as OLLAMA_UNIFIED_MAX_INPUT_BYTES,
)
from ollama_provider.transport import (
    OllamaHttpErrorResponse,
    OllamaHttpTransportError,
    OllamaImageInputUnsupported,
)
from ollama_provider.transport import (
    run_ollama_http_transport_process as _run_ollama_http_transport_process,
)

from branespace.plugin_api.contracts.model_infer_tools_v1 import AgentToolContractValidationError
from branespace.plugin_api.contracts.models.embed_v1 import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    ModelEmbeddingContractValidationError,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
    ModelEmbeddingVectorSpace,
)
from branespace.plugin_api.contracts.models.infer_contextual_v1 import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    ContextualModelInferenceRequest,
)
from branespace.plugin_api.contracts.models.infer_v1 import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    selected_model_id,
)
from branespace.plugin_api.model_context import model_native_payload
from branespace.plugin_api.runtime.provider_failure_v1 import (
    CapabilityProviderFailure,
    CapabilityProviderFailureCode,
)
from ollama_provider.embedding import VectorPool, context_length, partition
from ollama_provider.function_tools import (
    chat_payload,
    decode_chat_response,
    is_tool_request,
    parse_request,
    register_tool_contracts,
)
from ollama_provider.protocol import (
    OLLAMA_EMBEDDING_PROVIDER_ID,
    OLLAMA_PROVIDER_ID,
    OllamaProviderRuntimeError,
    _has_ollama_remote_model_reference,
    _model_embedding_response_from_ollama_response,
    _model_inference_request,
    _model_response_from_ollama_response,
    _ollama_base_url,
    _ollama_catalog_entries,
    _ollama_embedding_request_payload,
    _ollama_embedding_target,
    _ollama_embedding_vector_space,
    _ollama_exact_model_digest,
    _ollama_max_output_tokens,
    _ollama_model_capabilities,
    _ollama_model_input,
    _ollama_model_options_envelope,
    _ollama_model_options_query,
    _ollama_request_payload,
    _OllamaRequestRejected,
    _OllamaResourceUnavailable,
    _validate_ollama_local_model_details,
    apply_thinking_preference,
    inference_context_facts,
    prepare_model_request,
    retained_model_details,
)
from ollama_provider.structured_outputs import (
    StructuredTranslationError,
    register_structured_contract,
)
from ollama_provider.structured_outputs import (
    decode_response as decode_structured_response,
)
from ollama_provider.structured_outputs import (
    generate_payload as structured_generate_payload,
)
from ollama_provider.structured_outputs import (
    parse_request as parse_structured_request,
)
from ollama_provider.token_usage import report_token_usage

OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_PROVIDER_CLASS = "local_runtime"
OLLAMA_DATA_EGRESS_CLASS = "local_process"
OLLAMA_GENERATE_TIMEOUT_SECONDS = 180
OLLAMA_EMBED_COLD_START_TIMEOUT_SECONDS = 120
OLLAMA_METADATA_TIMEOUT_SECONDS = 10
OLLAMA_OPTIONS_DISCOVERY_TIMEOUT_SECONDS = 30
_OLLAMA_MAX_STREAM_LINE_BYTES = 1024 * 1024
_ACTIVITY_TEXT_DELTA_BYTES = 8 * 1024


class _OllamaHttpFailure(OllamaProviderRuntimeError):
    """A complete HTTP error response from the selected endpoint."""


class _OllamaModelDetailsCache:
    """Bounded advisory facts; every caller still checks live model custody.

    Misses publish only after the caller confirms their digest with live tags.
    Catalogs acquire entries in sorted model order, avoiding single-flight cycles.
    No permissions, requests, responses, or failed observations are retained.
    """

    def __init__(self):
        self._lock = Lock()
        self._entries = OrderedDict()
        self._inflight = {}

    @contextmanager
    def batch(self):
        pending = {}
        try:
            yield pending
        finally:
            for key, (future, _) in pending.items():
                self._finish(key, future, None)

    def resolve(self, key, *, deadline, pending, fetch, on_immediate_hit=None):
        with self._lock:
            cached = self._entries.pop(key, None)
            if cached is not None and cached[0] > _metadata_clock():
                self._entries[key] = cached
                if on_immediate_hit is not None:
                    on_immediate_hit()
                return deepcopy(cached[1])
            future = self._inflight.get(key)
            owner = future is None
            if owner:
                if len(self._inflight) >= 256:
                    raise OllamaProviderRuntimeError("provider metadata capacity unavailable")
                future = Future()
                self._inflight[key] = future
        if not owner:
            try:
                return deepcopy(future.result(timeout=_remaining_ollama_metadata_time(deadline)))
            except FutureTimeoutError:
                raise OllamaProviderRuntimeError("provider timeout") from None
        pending[key] = (future, None)
        details = fetch()
        pending[key] = (future, details)
        return deepcopy(details)

    def confirm(self, pending, digests):
        for key, (future, details) in tuple(pending.items()):
            self._finish(key, future, details if digests.get(key[-2]) == key[-1] else None)
            del pending[key]

    def _finish(self, key, future, details):
        with self._lock:
            if self._inflight.get(key) is not future:
                return
            del self._inflight[key]
            if details is not None:
                self._entries[key] = (_metadata_clock() + 60.0, deepcopy(details))
                while len(self._entries) > 256:
                    self._entries.popitem(last=False)
                future.set_result(details)
            else:
                future.set_exception(OllamaProviderRuntimeError("provider metadata unavailable"))


_model_details_cache = _OllamaModelDetailsCache()


def _cached_ollama_model_details(
    *, base_url, settings, model_id, digest, deadline, pending, on_immediate_hit=None
):
    # Only a digest of exact connection settings is retained, never credentials.
    settings_digest = sha256(
        json.dumps(dict(settings), sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).digest()

    def fetch():
        response = _post_ollama_json(
            url=f"{base_url}/show",
            payload={"model": model_id},
            timeout=_ollama_metadata_timeout(deadline),
        )
        _validate_ollama_local_model_details(response)
        capabilities = _ollama_model_capabilities(response)
        return retained_model_details(response, capabilities)

    return _model_details_cache.resolve(
        (base_url, settings_digest, model_id, digest),
        deadline=deadline,
        pending=pending,
        fetch=fetch,
        on_immediate_hit=on_immediate_hit,
    )


def handle_model_infer(request, context):
    if isinstance(request.payload, Mapping) and "result_schema" in request.payload:
        return _handle_model_infer_structured(request, context)
    if is_tool_request(request.payload):
        return _handle_model_infer_tools(request, context)
    try:
        model_request = _model_inference_request(request.payload)
        model_input = _ollama_model_input(model_request)
        model_id = selected_model_id(model_request.payload)
        if model_id is None:
            raise _OllamaRequestRejected("selected model id is unavailable")
        if len(model_id) > 255:
            raise _OllamaRequestRejected("selected model id is unavailable")
        _ollama_max_output_tokens(model_request)
    except _OllamaRequestRejected:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.REQUEST_REJECTED)
    except Exception:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.PROVIDER_FAILED)

    try:
        connection = context.require_default_connection(OLLAMA_CONNECTION_TYPE_ID)
    except Exception:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.PROVIDER_FAILED)

    try:
        base_url = _ollama_base_url(connection.settings)
        provider_payload = _ollama_request_payload(
            model_request,
            settings=connection.settings,
            model_input=model_input,
        )
        activity_available = getattr(context, "activity_available", False) is True
    except _OllamaRequestRejected:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.REQUEST_REJECTED)
    except Exception:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.PROVIDER_FAILED)

    try:
        digest, details = _require_current_ollama_local_model(
            base_url=base_url,
            model_id=model_id,
            required_capability="completion",
        )
        apply_thinking_preference(provider_payload, context, connection.settings, details)
        provider_payload = model_native_payload(
            context, request.payload, provider_payload, model_revision=digest
        )
    except _OllamaResourceUnavailable:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.RESOURCE_UNAVAILABLE)
    except Exception:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.PROVIDER_FAILED)

    if getattr(context, "model_request_prepared", False) is True:
        activity_available = provider_payload.get("stream") is True
    if activity_available:
        provider_payload["stream"] = True

    def send(native, timeout):
        options = dict(url=f"{base_url}/generate", payload=native, timeout=timeout)
        if activity_available:
            return _post_ollama_streaming_json(**options, context=context)
        return _post_ollama_json(**options)

    try:
        provider_response = _send_inference(
            request, context, provider_payload, details, digest, connection, send
        )
    except _OllamaHttpFailure:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.PROVIDER_FAILED)
    except TimeoutError:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.TIMEOUT)
    except _OllamaResourceUnavailable:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.RESOURCE_UNAVAILABLE)
    except OllamaImageInputUnsupported:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.REQUEST_REJECTED)
    report_token_usage(context, provider_response)
    return _model_response_from_ollama_response(
        provider_response,
        expected_model_id=model_id,
        request_schema_id=(
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
            if isinstance(model_request, ContextualModelInferenceRequest)
            else MODEL_INFER_REQUEST_SCHEMA_ID
        ),
    )


def _handle_model_infer_structured(request, context):
    try:
        structured_request = parse_structured_request(request.payload)
    except StructuredTranslationError:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.REQUEST_REJECTED)
    try:
        connection = context.require_default_connection(OLLAMA_CONNECTION_TYPE_ID)
        base_url = _ollama_base_url(connection.settings)
        provider_payload = structured_generate_payload(
            structured_request, settings=connection.settings
        )
        digest, details = _require_current_ollama_local_model(
            base_url=base_url,
            model_id=provider_payload["model"],
            required_capability="completion",
        )
        apply_thinking_preference(provider_payload, context, connection.settings, details)
        provider_payload = model_native_payload(
            context, request.payload, provider_payload, model_revision=digest
        )
    except _OllamaRequestRejected:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.REQUEST_REJECTED)
    except _OllamaResourceUnavailable:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.RESOURCE_UNAVAILABLE)
    except Exception:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.PROVIDER_FAILED)
    # Structured values are admitted only as complete bounded responses, even
    # when the parent has activity observers. No partial value is published.
    http_request = urllib.request.Request(
        f"{base_url}/generate",
        data=json.dumps(provider_payload, separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        raw = _run_ollama_http_transport_process(
            http_request, timeout=OLLAMA_GENERATE_TIMEOUT_SECONDS
        )
    except OllamaHttpErrorResponse:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.PROVIDER_FAILED)
    except OllamaHttpTransportError:
        raise OllamaProviderRuntimeError(
            "provider structured inference transport failure"
        ) from None
    report_token_usage(context, raw)
    try:
        return decode_structured_response(raw, request=structured_request).payload
    except StructuredTranslationError:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.PROVIDER_FAILED)


def _handle_model_infer_tools(request, context):
    try:
        tool_request, base_payload = parse_request(request.payload)
        model_request = _model_inference_request(base_payload)
        model_input = _ollama_model_input(model_request)
        _ollama_max_output_tokens(model_request)
        model_id = selected_model_id(model_request.payload)
    except _OllamaRequestRejected, AgentToolContractValidationError:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.REQUEST_REJECTED)
    except Exception:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.PROVIDER_FAILED)
    try:
        connection = context.require_default_connection(OLLAMA_CONNECTION_TYPE_ID)
        base_url = _ollama_base_url(connection.settings)
        provider_payload = chat_payload(
            tool_request,
            _ollama_request_payload(
                model_request,
                settings=connection.settings,
                model_input=model_input,
            ),
        )
        digest, details = _require_current_ollama_local_model(
            base_url=base_url,
            model_id=model_id,
            required_capability="tools",
        )
        apply_thinking_preference(provider_payload, context, connection.settings, details)
        provider_payload = model_native_payload(
            context, request.payload, provider_payload, model_revision=digest
        )
        capabilities = _ollama_model_capabilities(details)
        if "completion" not in capabilities:
            raise _OllamaResourceUnavailable("provider model is unavailable")
    except _OllamaRequestRejected:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.REQUEST_REJECTED)
    except _OllamaResourceUnavailable:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.RESOURCE_UNAVAILABLE)
    except Exception:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.PROVIDER_FAILED)

    # A tool proposal is admitted only after one complete bounded response. No
    # stream fragment or provider-private thinking is sent to activity observers.
    def send(native, timeout):
        http_request = urllib.request.Request(
            f"{base_url}/chat",
            data=json.dumps(native, separators=(",", ":")).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        transport_options = (
            {"max_input_bytes": OLLAMA_UNIFIED_MAX_INPUT_BYTES}
            if tool_request["schema_version"] == 4
            else {}
        )
        return _run_ollama_http_transport_process(
            http_request, timeout=timeout, **transport_options
        )

    try:
        raw = _send_inference(request, context, provider_payload, details, digest, connection, send)
    except OllamaHttpErrorResponse:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.PROVIDER_FAILED)
    except TimeoutError:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.TIMEOUT)
    except _OllamaResourceUnavailable:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.RESOURCE_UNAVAILABLE)
    except OllamaImageInputUnsupported:
        return CapabilityProviderFailure(CapabilityProviderFailureCode.REQUEST_REJECTED)
    except OllamaHttpTransportError:
        raise OllamaProviderRuntimeError("provider tool inference transport failure") from None
    report_token_usage(context, raw)
    return decode_chat_response(
        raw, expected_model_id=model_id, request_schema_version=tool_request["schema_version"]
    ).payload


def _send_inference(request, context, native, details, digest, connection, send):
    from branespace.plugin_api.model_context import send_with_image_fallback
    from ollama_provider.image_accounting import estimate_input_tokens, without_images

    alternative = without_images(native)
    if not native.get("images") and not any(
        message.get("images") for message in native.get("messages", ())
    ):
        return send(native, OLLAMA_GENERATE_TIMEOUT_SECONDS)
    supported = "vision" in _ollama_model_capabilities(details)
    if alternative is None and not supported:
        raise OllamaImageInputUnsupported("provider model does not support image input")

    def revalidate(remaining):
        current = context.require_default_connection(OLLAMA_CONNECTION_TYPE_ID)
        if current is not connection and (
            current.connection_id != connection.connection_id
            or current.settings != connection.settings
        ):
            raise _OllamaResourceUnavailable("provider connection changed")
        _require_current_ollama_local_model(
            base_url=_ollama_base_url(current.settings),
            model_id=native["model"],
            required_capability="tools" if "messages" in native else "completion",
            expected_revision=f"sha256:{digest}",
            deadline=monotonic() + remaining,
        )

    return send_with_image_fallback(
        context,
        request.payload,
        native,
        alternative=alternative,
        image_supported=supported,
        rejection=OllamaImageInputUnsupported,
        send=send,
        revalidate=revalidate,
        measure=lambda body, _left: (
            estimate_input_tokens(body, connection.settings)
            + len(details.get("template", "").encode())
        ),
        timeout=OLLAMA_GENERATE_TIMEOUT_SECONDS,
        model_revision=digest,
    )


def handle_model_embed(request, context):
    deadline = monotonic() + OLLAMA_EMBED_COLD_START_TIMEOUT_SECONDS
    try:
        model_request = ModelEmbeddingRequest.from_payload(request.payload)
    except ModelEmbeddingContractValidationError:
        raise OllamaProviderRuntimeError("invalid model embedding request") from None
    vector_space = _ollama_embedding_vector_space(
        context=context,
        model_request=model_request,
    )
    connection = context.require_default_connection(OLLAMA_CONNECTION_TYPE_ID)
    base_url = _ollama_base_url(connection.settings)
    limit = _require_current_ollama_embedding_target(
        base_url=base_url,
        model_id=model_request.requested_model_id,
        vector_space=vector_space,
        deadline=deadline,
    )
    chunks = partition(model_request.text_inputs, limit=limit)
    pool = VectorPool(len(model_request.text_inputs), vector_space.dimensions)
    for offset in range(0, len(chunks), 64):
        batch = chunks[offset : offset + 64]
        # This operation-scoped resolver rechecks Core authority for every batch.
        current = context.require_default_connection(OLLAMA_CONNECTION_TYPE_ID)
        if _ollama_base_url(current.settings) != base_url:
            raise OllamaProviderRuntimeError("embedding connection changed")
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise OllamaProviderRuntimeError("provider timeout")
        batch_request = ModelEmbeddingRequest.from_payload(
            {
                **dict(model_request.payload),
                "input": [{"type": "text", "text": chunk.text} for chunk in batch],
            }
        )
        response = _post_ollama_json(
            url=f"{base_url}/embed",
            payload=_ollama_embedding_request_payload(batch_request, context_length=limit),
            timeout=remaining,
        )
        report_token_usage(context, response, embedding=True)
        _require_current_ollama_embedding_revision(
            base_url=base_url,
            model_id=model_request.requested_model_id,
            vector_space=vector_space,
            deadline=deadline,
        )
        if monotonic() >= deadline:
            raise OllamaProviderRuntimeError("provider timeout")
        translated = ModelEmbeddingResponse.from_payload(
            _model_embedding_response_from_ollama_response(
                response,
                model_request=batch_request,
                vector_space=vector_space,
            )
        )
        for chunk, vector in zip(batch, translated.float_vectors, strict=True):
            pool.add(chunk, vector)
    return _model_embedding_response_from_ollama_response(
        {"model": model_request.requested_model_id, "embeddings": pool.finish()},
        model_request=model_request,
        vector_space=vector_space,
    )


def resolve_ollama_inference_options(query, context):
    return _resolve_ollama_model_options(
        query=query,
        context=context,
        provider_id=OLLAMA_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        required_capability="completion",
    )


def resolve_ollama_embedding_options(query, context):
    return _resolve_ollama_model_options(
        query=query,
        context=context,
        provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        required_capability="embedding",
    )


def _resolve_ollama_model_options(
    *,
    query,
    context,
    provider_id: str,
    capability_name: str,
    required_capability: str,
) -> dict[str, object]:
    with _model_details_cache.batch() as pending:
        return _discover_ollama_model_options(
            query=query,
            context=context,
            provider_id=provider_id,
            capability_name=capability_name,
            required_capability=required_capability,
            pending=pending,
        )


def _discover_ollama_model_options(
    *,
    query,
    context,
    provider_id,
    capability_name,
    required_capability,
    pending,
):
    requested_model_id, max_options = _ollama_model_options_query(query)
    settings = context.require_bound_connection_settings()
    base_url = _ollama_base_url(settings)
    discovery_deadline = monotonic() + OLLAMA_OPTIONS_DISCOVERY_TIMEOUT_SECONDS
    tags_response = _get_ollama_json(
        url=f"{base_url}/tags",
        timeout=_ollama_metadata_timeout(discovery_deadline),
    )
    _require_ollama_metadata_deadline(discovery_deadline)

    if requested_model_id is None:
        candidates = _ollama_catalog_entries(tags_response)
    else:
        digest = _ollama_exact_model_digest(
            tags_response,
            model_id=requested_model_id,
        )
        if digest is None:
            _require_ollama_metadata_deadline(discovery_deadline)
            return _ollama_model_options_envelope(
                provider_id=provider_id,
                capability_name=capability_name,
                options=(
                    {
                        "model_id": requested_model_id,
                        "availability": "unavailable",
                        "resolved_target": None,
                    },
                ),
            )
        candidates = ((requested_model_id, digest),)

    running = None
    if capability_name == MODEL_INFER_CAPABILITY_NAME:
        # Missing runtime capacity remains explicitly unreported.
        with suppress(Exception):
            running = _get_ollama_json(
                url=f"{base_url}/ps",
                timeout=_ollama_metadata_timeout(discovery_deadline),
            )
    provisional_options: list[tuple[dict[str, object], str]] = []
    immediate_hits = []
    for model_id, digest in candidates:
        show_response = _cached_ollama_model_details(
            base_url=base_url,
            settings=settings,
            model_id=model_id,
            digest=digest,
            deadline=discovery_deadline,
            pending=pending,
            on_immediate_hit=lambda: immediate_hits.append(True),
        )
        _require_ollama_metadata_deadline(discovery_deadline)
        _validate_ollama_local_model_details(show_response)
        capabilities = _ollama_model_capabilities(show_response)
        available = required_capability in capabilities
        resolved_target = (
            inference_context_facts(settings, show_response, running, model_id, digest)
            if available and capability_name == MODEL_INFER_CAPABILITY_NAME
            else None
        )
        if available and capability_name == MODEL_EMBED_CAPABILITY_NAME:
            resolved_target = _ollama_embedding_target(
                digest=digest,
                show_response=show_response,
            )
        option: dict[str, object] = {
            "model_id": model_id,
            "availability": "available" if available else "unavailable",
            "resolved_target": resolved_target,
        }
        if (
            available
            and capability_name == MODEL_INFER_CAPABILITY_NAME
            and getattr(query, "include_input_support", False) is True
        ):
            option["supports_image_input"] = "vision" in capabilities
        if requested_model_id is not None:
            provisional_options.append((option, digest))
            break
        if available:
            provisional_options.append((option, digest))
            if len(provisional_options) == max_options:
                break

    if not candidates:
        _require_ollama_metadata_deadline(discovery_deadline)
        return _ollama_model_options_envelope(
            provider_id=provider_id,
            capability_name=capability_name,
            options=(),
        )

    if requested_model_id is not None and immediate_hits:
        # The current tags already joined exact cached details without intervening
        # I/O. A miss or single-flight wait still needs the closing revision check.
        _require_ollama_metadata_deadline(discovery_deadline)
        return _ollama_model_options_envelope(
            provider_id=provider_id,
            capability_name=capability_name,
            options=tuple(option for option, _digest in provisional_options),
        )

    current_tags = _get_ollama_json(
        url=f"{base_url}/tags",
        timeout=_ollama_metadata_timeout(discovery_deadline),
    )
    _require_ollama_metadata_deadline(discovery_deadline)
    if requested_model_id is None:
        current_digests = dict(_ollama_catalog_entries(current_tags))
    else:
        current_digests = {
            requested_model_id: _ollama_exact_model_digest(
                current_tags,
                model_id=requested_model_id,
            )
        }
    _model_details_cache.confirm(pending, current_digests)
    options = tuple(
        option
        for option, expected_digest in provisional_options
        if current_digests.get(option["model_id"]) == expected_digest
    )
    if requested_model_id is not None and not options:
        options = (
            {
                "model_id": requested_model_id,
                "availability": "unavailable",
                "resolved_target": None,
            },
        )
    _require_ollama_metadata_deadline(discovery_deadline)
    return _ollama_model_options_envelope(
        provider_id=provider_id,
        capability_name=capability_name,
        options=options,
    )


def _ollama_metadata_timeout(deadline: float) -> int | float:
    remaining = _remaining_ollama_metadata_time(deadline)
    return min(OLLAMA_METADATA_TIMEOUT_SECONDS, remaining)


def _require_ollama_metadata_deadline(deadline: float) -> None:
    _remaining_ollama_metadata_time(deadline)


def _remaining_ollama_metadata_time(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise OllamaProviderRuntimeError("provider timeout")
    return remaining


def _require_current_ollama_embedding_revision(
    *,
    base_url: str,
    model_id: str,
    vector_space: ModelEmbeddingVectorSpace,
    deadline: float = float("inf"),
) -> None:
    expected_revision = vector_space.payload["revision_id"]
    current_digest = _ollama_exact_model_digest(
        _get_ollama_json(
            url=f"{base_url}/tags",
            timeout=_ollama_metadata_timeout(deadline),
        ),
        model_id=model_id,
    )
    if current_digest is None or f"sha256:{current_digest}" != expected_revision:
        raise OllamaProviderRuntimeError("provider model revision changed")


def _require_current_ollama_local_model(
    *,
    base_url: str,
    model_id: str,
    required_capability: str,
    expected_revision: str | None = None,
    deadline: float = float("inf"),
) -> tuple[str, Mapping[str, object]]:
    digest = _ollama_exact_model_digest(
        _get_ollama_json(
            url=f"{base_url}/tags",
            timeout=_ollama_metadata_timeout(deadline),
        ),
        model_id=model_id,
    )
    if digest is None:
        raise _OllamaResourceUnavailable("provider model is unavailable")
    if expected_revision is not None and f"sha256:{digest}" != expected_revision:
        raise _OllamaResourceUnavailable("provider model revision changed")

    show_response = _post_ollama_json(
        url=f"{base_url}/show",
        payload={"model": model_id},
        timeout=_ollama_metadata_timeout(deadline),
    )
    _validate_ollama_local_model_details(show_response)
    if required_capability not in _ollama_model_capabilities(show_response):
        raise _OllamaResourceUnavailable("provider model is unavailable")

    current_digest = _ollama_exact_model_digest(
        _get_ollama_json(
            url=f"{base_url}/tags",
            timeout=_ollama_metadata_timeout(deadline),
        ),
        model_id=model_id,
    )
    if current_digest != digest:
        raise _OllamaResourceUnavailable("provider model revision changed")
    return digest, show_response


def _require_current_ollama_embedding_target(
    *,
    base_url: str,
    model_id: str,
    vector_space: ModelEmbeddingVectorSpace,
    deadline: float = float("inf"),
) -> int:
    digest, show_response = _require_current_ollama_local_model(
        base_url=base_url,
        model_id=model_id,
        required_capability="embedding",
        expected_revision=vector_space.payload["revision_id"],
        deadline=deadline,
    )
    resolved_target = _ollama_embedding_target(
        digest=digest,
        show_response=show_response,
    )
    if any(
        vector_space.payload[field_name] != field_value
        for field_name, field_value in resolved_target.items()
    ):
        raise OllamaProviderRuntimeError("model embedding vector space is unavailable")
    return context_length(show_response)


def _post_ollama_json(
    *,
    url: str,
    payload: Mapping[str, object],
    timeout: int | float,
) -> Mapping[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(dict(payload), separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    return _send_ollama_json_request(request, timeout=timeout)


def _post_ollama_streaming_json(
    *,
    url: str,
    payload: Mapping[str, object],
    timeout: int | float,
    context,
) -> Mapping[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(dict(payload), separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    expected_model_id = payload.get("model")
    if type(expected_model_id) is not str:
        raise OllamaProviderRuntimeError("provider request model was invalid")
    parser = _OllamaGenerateStreamParser(
        context,
        expected_model_id=expected_model_id,
    )
    try:
        _run_ollama_http_transport_process(
            request,
            timeout=timeout,
            on_chunk=parser.feed,
        )
    except OllamaImageInputUnsupported:
        raise
    except OllamaHttpErrorResponse:
        raise _OllamaHttpFailure("provider HTTP failure") from None
    except OllamaHttpTransportError as exc:
        raise OllamaProviderRuntimeError(str(exc)) from None
    return parser.finish()


class _OllamaGenerateStreamParser:
    __slots__ = (
        "_buffer",
        "_context",
        "_expected_model_id",
        "_response_parts",
        "_terminal",
    )

    def __init__(self, context, *, expected_model_id: str) -> None:
        self._buffer = bytearray()
        self._context = context
        self._expected_model_id = expected_model_id
        self._response_parts: list[str] = []
        self._terminal: dict[str, object] | None = None

    def feed(self, chunk: bytes) -> None:
        if type(chunk) is not bytes or not chunk:
            raise OllamaProviderRuntimeError("provider returned invalid event stream")
        self._buffer.extend(chunk)
        while (newline := self._buffer.find(b"\n")) >= 0:
            raw_line = bytes(self._buffer[:newline]).rstrip(b"\r")
            del self._buffer[: newline + 1]
            if raw_line:
                self._consume_line(raw_line)
        if len(self._buffer) > _OLLAMA_MAX_STREAM_LINE_BYTES:
            raise OllamaProviderRuntimeError("provider returned invalid event stream")

    def finish(self) -> Mapping[str, object]:
        if bytes(self._buffer).strip():
            self._consume_line(bytes(self._buffer).strip())
            self._buffer.clear()
        if self._terminal is None:
            raise OllamaProviderRuntimeError("provider stream had no terminal response")
        terminal = dict(self._terminal)
        terminal["response"] = "".join(self._response_parts)
        return terminal

    def _consume_line(self, raw_line: bytes) -> None:
        if len(raw_line) > _OLLAMA_MAX_STREAM_LINE_BYTES or self._terminal is not None:
            raise OllamaProviderRuntimeError("provider returned invalid event stream")
        try:
            decoded = json.loads(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OllamaProviderRuntimeError("provider returned invalid event stream") from exc
        if type(decoded) is not dict or type(decoded.get("done")) is not bool:
            raise OllamaProviderRuntimeError("provider returned invalid event stream")
        if decoded.get("model") != self._expected_model_id or _has_ollama_remote_model_reference(
            decoded
        ):
            raise OllamaProviderRuntimeError("provider response model was invalid")
        response = decoded.get("response")
        if type(response) is not str:
            raise OllamaProviderRuntimeError("provider returned invalid event stream")
        if response:
            self._response_parts.append(response)
            _emit_output_text_delta(self._context, response)
        if decoded["done"] is True:
            self._terminal = decoded


def _emit_output_text_delta(context, text: str) -> None:
    remaining = text
    while remaining:
        encoded = remaining.encode("utf-8")
        if len(encoded) <= _ACTIVITY_TEXT_DELTA_BYTES:
            piece = remaining
            remaining = ""
        else:
            raw_piece = encoded[:_ACTIVITY_TEXT_DELTA_BYTES]
            piece = raw_piece.decode("utf-8", errors="ignore")
            if not piece:
                raise OllamaProviderRuntimeError("provider returned invalid event stream")
            remaining = remaining[len(piece) :]
        context.emit_activity("output_text_delta", {"text": piece})


def _get_ollama_json(
    *,
    url: str,
    timeout: int | float,
) -> Mapping[str, object]:
    return _send_ollama_json_request(
        urllib.request.Request(url, method="GET"),
        timeout=timeout,
    )


def _send_ollama_json_request(
    request: urllib.request.Request,
    *,
    timeout: int | float,
) -> Mapping[str, object]:
    try:
        raw_body = _run_ollama_http_transport_process(request, timeout=timeout)
    except OllamaImageInputUnsupported:
        raise
    except OllamaHttpErrorResponse:
        raise _OllamaHttpFailure("provider HTTP failure") from None
    except OllamaHttpTransportError as exc:
        raise OllamaProviderRuntimeError(str(exc)) from None

    try:
        decoded = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OllamaProviderRuntimeError("provider returned invalid JSON") from exc
    if not isinstance(decoded, Mapping):
        raise OllamaProviderRuntimeError("provider response was not an object")
    return decoded


def _read_ollama_response_body(
    response,
    *,
    max_bytes: int | None = None,
) -> bytes:
    if max_bytes is None:
        max_bytes = OLLAMA_MAX_RESPONSE_BYTES
    raw_body = response.read(max_bytes + 1)
    if not isinstance(raw_body, bytes):
        raise OllamaProviderRuntimeError("provider response body was invalid")
    if len(raw_body) > max_bytes:
        raise OllamaProviderRuntimeError("provider response exceeded size limit")
    return raw_body


def register(context) -> None:
    from ollama_setup.workflow import register as register_setup

    context.provide_capability(
        provider_id=OLLAMA_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_infer,
        model_request_preparer=prepare_model_request,
    )
    context.declare_provider_contract(
        provider_id=OLLAMA_PROVIDER_ID,
        steward_plugin_id=MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_INFER_CONTRACT_ID,
        contract_digest=MODEL_INFER_CONTRACT_DIGEST,
    )
    context.declare_provider_contract(
        provider_id=OLLAMA_PROVIDER_ID,
        steward_plugin_id=MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        contract_digest=MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    )
    context.declare_model_inference_authority(
        provider_id=OLLAMA_PROVIDER_ID,
        provider_class=OLLAMA_PROVIDER_CLASS,
        data_egress_class=OLLAMA_DATA_EGRESS_CLASS,
        connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
    )
    register_tool_contracts(context, provider_id=OLLAMA_PROVIDER_ID)
    register_structured_contract(context, provider_id=OLLAMA_PROVIDER_ID)
    context.declare_model_provider_options(
        provider_id=OLLAMA_PROVIDER_ID,
        resolver=resolve_ollama_inference_options,
    )
    context.provide_capability(
        provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_embed,
    )
    context.declare_provider_contract(
        provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
        steward_plugin_id=MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_EMBED_CONTRACT_ID,
        contract_digest=MODEL_EMBED_CONTRACT_DIGEST,
    )
    context.declare_model_embedding_authority(
        provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
        provider_class=OLLAMA_PROVIDER_CLASS,
        data_egress_class=OLLAMA_DATA_EGRESS_CLASS,
        connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
    )
    context.declare_model_provider_options(
        provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
        resolver=resolve_ollama_embedding_options,
    )
    register_setup(context)
