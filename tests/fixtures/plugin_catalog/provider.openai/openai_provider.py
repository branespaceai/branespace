from __future__ import annotations

import base64
import json
import math
import struct
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence

from branespace.plugin_api.contracts.models.embed_v1 import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    ModelEmbeddingContractValidationError,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
    ModelEmbeddingVectorSpace,
    validate_model_embed_response_for_vector_space,
)
from branespace.plugin_api.contracts.models.infer_contextual_v1 import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    ContextualModelInferenceContractValidationError,
    ContextualModelInferenceRequest,
)
from branespace.plugin_api.contracts.models.infer_v1 import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
    selected_model_id,
)
from branespace.plugin_api.runtime.provider_failure_v1 import (
    CapabilityProviderFailure,
    CapabilityProviderFailureCode,
)

from branespace_openai_http_transport import (
    HTTP_MAX_RESPONSE_BYTES as OPENAI_MAX_RESPONSE_BYTES,
)
from branespace_openai_http_transport import (
    OpenAIHttpTransportError,
)
from branespace_openai_http_transport import (
    run_openai_http_transport_process as _run_openai_http_transport_process,
)

OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.openai.embedding"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
OPENAI_PROVIDER_CLASS = "cloud_api"
OPENAI_DATA_EGRESS_CLASS = "external_provider"
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
OPENAI_EMBEDDINGS_URL = "https://api.openai.com/v1/embeddings"
OPENAI_MODELS_URL = "https://api.openai.com/v1/models"
OPENAI_TIMEOUT_SECONDS = 30
OPENAI_CATALOG_TIMEOUT_SECONDS = 10
OPENAI_CATALOG_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
OPENAI_EMBEDDING_PREPROCESSING_ID = "openai.embedding.raw_text.v1"
OPENAI_EMBEDDING_MODELS = (
    ("text-embedding-3-small", 1_536),
    ("text-embedding-3-large", 3_072),
)
OPENAI_INFERENCE_MODELS = ("gpt-5.6", "gpt-5.5")
MODEL_PROVIDER_OPTIONS_SCHEMA_ID = "model.provider_options.v1"
MODEL_PROVIDER_ACCOUNT_CATALOG_QUERY_SCHEMA_ID = "model.provider_account_catalog.query.v1"
MODEL_PROVIDER_ACCOUNT_CATALOG_SCHEMA_ID = "model.provider_account_catalog.v1"
_OPENAI_EMBEDDING_DIMENSIONS = dict(OPENAI_EMBEDDING_MODELS)
_MODEL_PROVIDER_OPTIONS_MAX_OPTIONS = 256
_OPENAI_MAX_STREAM_EVENT_BYTES = 1024 * 1024
_ACTIVITY_TEXT_DELTA_BYTES = 8 * 1024


class OpenAIProviderRuntimeError(RuntimeError):
    """Raised for sanitized OpenAI provider runtime failures."""


def handle_model_infer(request, context):
    try:
        return _handle_model_infer(request, context)
    except OpenAIHttpTransportError as exc:
        return _provider_failure(exc.failure_code)
    except OpenAIProviderRuntimeError:
        return _provider_failure(CapabilityProviderFailureCode.PROVIDER_FAILED)


def _handle_model_infer(request, context):
    model_request = _model_inference_request(request.payload)
    connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
    organization_id = _openai_organization_id(connection.settings)
    api_key = connection.require_secret("api_key").reveal()
    provider_payload = _openai_request_payload(model_request)
    if getattr(context, "activity_available", False) is True:
        provider_payload["stream"] = True
        provider_response = _post_openai_streaming_response(
            url=OPENAI_RESPONSES_URL,
            payload=provider_payload,
            api_key=api_key,
            organization_id=organization_id,
            timeout=OPENAI_TIMEOUT_SECONDS,
            context=context,
        )
    else:
        provider_response = _post_openai_json(
            url=OPENAI_RESPONSES_URL,
            payload=provider_payload,
            api_key=api_key,
            organization_id=organization_id,
            timeout=OPENAI_TIMEOUT_SECONDS,
        )
    return _model_response_from_openai_response(
        provider_response,
        request_schema_id=(
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
            if isinstance(model_request, ContextualModelInferenceRequest)
            else MODEL_INFER_REQUEST_SCHEMA_ID
        ),
    )


def handle_model_embed(request, context):
    try:
        return _handle_model_embed(request, context)
    except OpenAIHttpTransportError as exc:
        return _provider_failure(exc.failure_code)
    except OpenAIProviderRuntimeError:
        return _provider_failure(CapabilityProviderFailureCode.PROVIDER_FAILED)


def _handle_model_embed(request, context):
    try:
        model_request = ModelEmbeddingRequest.from_payload(request.payload)
    except ModelEmbeddingContractValidationError:
        raise OpenAIProviderRuntimeError("invalid model embedding request") from None
    vector_space = _openai_embedding_vector_space(
        context=context,
        model_request=model_request,
    )
    connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
    organization_id = _openai_organization_id(connection.settings)
    api_key = connection.require_secret("api_key").reveal()
    provider_response = _post_openai_json(
        url=OPENAI_EMBEDDINGS_URL,
        payload=_openai_embedding_request_payload(model_request),
        api_key=api_key,
        organization_id=organization_id,
        timeout=OPENAI_TIMEOUT_SECONDS,
    )
    return _model_embedding_response_from_openai_response(
        provider_response,
        model_request=model_request,
        vector_space=vector_space,
    )


def _provider_failure(code: object) -> CapabilityProviderFailure:
    if type(code) is not CapabilityProviderFailureCode:
        try:
            code = CapabilityProviderFailureCode(code)
        except TypeError, ValueError:
            code = CapabilityProviderFailureCode.PROVIDER_FAILED
    return CapabilityProviderFailure(code)


def resolve_openai_inference_options(query, context):
    del context
    return _openai_model_options_envelope(
        query=query,
        provider_id=OPENAI_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        supported_models=OPENAI_INFERENCE_MODELS,
        embedding_dimensions=None,
        explicit_model_predicate=_openai_responses_model_id_supported,
    )


def resolve_openai_embedding_options(query, context):
    del context
    return _openai_model_options_envelope(
        query=query,
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        supported_models=tuple(model_id for model_id, _dimensions in OPENAI_EMBEDDING_MODELS),
        embedding_dimensions=_OPENAI_EMBEDDING_DIMENSIONS,
        explicit_model_predicate=None,
    )


def resolve_openai_account_catalog(query, context):
    max_models = _openai_account_catalog_query(query)
    connection = context.require_bound_connection()
    organization_id = _openai_organization_id(connection.settings)
    api_key = connection.require_secret("api_key").reveal()
    response = _get_openai_json(
        url=OPENAI_MODELS_URL,
        api_key=api_key,
        organization_id=organization_id,
        timeout=OPENAI_CATALOG_TIMEOUT_SECONDS,
        max_response_bytes=OPENAI_CATALOG_MAX_RESPONSE_BYTES,
    )
    return _openai_account_catalog_envelope(response, max_models=max_models)


def resolve_openai_embedding_target(model_id: str) -> dict[str, object]:
    try:
        dimensions = _OPENAI_EMBEDDING_DIMENSIONS[model_id]
    except KeyError, TypeError:
        raise OpenAIProviderRuntimeError("OpenAI embedding model is unsupported") from None
    return {
        "revision_kind": "provider_managed",
        "revision_id": model_id,
        "dimensions": dimensions,
        "query_preprocessing_id": OPENAI_EMBEDDING_PREPROCESSING_ID,
        "document_preprocessing_id": OPENAI_EMBEDDING_PREPROCESSING_ID,
        "normalization": "unit_l2",
    }


def _openai_model_options_envelope(
    *,
    query,
    provider_id: str,
    capability_name: str,
    supported_models: tuple[str, ...],
    embedding_dimensions: Mapping[str, int] | None,
    explicit_model_predicate,
) -> dict[str, object]:
    requested_model_id, max_options = _openai_model_options_query(query)
    selected_models = (
        supported_models[:max_options] if requested_model_id is None else (requested_model_id,)
    )

    options: list[dict[str, object]] = []
    for model_id in selected_models:
        # Inference is a pass-through to the Responses API. An exact requested id
        # is adapter-supported, not a claim about the configured account's entitlement.
        available = model_id in supported_models or (
            requested_model_id is not None
            and explicit_model_predicate is not None
            and explicit_model_predicate(model_id)
        )
        resolved_target = None
        if available and embedding_dimensions is not None:
            resolved_target = resolve_openai_embedding_target(model_id)
        options.append(
            {
                "model_id": model_id,
                "availability": "available" if available else "unavailable",
                "resolved_target": resolved_target,
            }
        )
    return {
        "schema_id": MODEL_PROVIDER_OPTIONS_SCHEMA_ID,
        "provider_id": provider_id,
        "capability_name": capability_name,
        "options": tuple(options),
    }


def _openai_model_options_query(query) -> tuple[str | None, int]:
    try:
        requested_model_id = query.requested_model_id
        max_options = query.max_options
    except AttributeError:
        raise OpenAIProviderRuntimeError("invalid model provider options query") from None
    if type(max_options) is not int or not 1 <= max_options <= _MODEL_PROVIDER_OPTIONS_MAX_OPTIONS:
        raise OpenAIProviderRuntimeError("invalid model provider options query")
    if requested_model_id is not None and (
        type(requested_model_id) is not str
        or not requested_model_id
        or requested_model_id != requested_model_id.strip()
        or len(requested_model_id) > 255
        or any(0xD800 <= ord(character) <= 0xDFFF for character in requested_model_id)
    ):
        raise OpenAIProviderRuntimeError("invalid model provider options query")
    return requested_model_id, max_options


def _openai_account_catalog_query(query) -> int:
    try:
        schema_id = query.schema_id
        max_models = query.max_models
    except AttributeError:
        raise OpenAIProviderRuntimeError("invalid model provider account catalog query") from None
    if (
        schema_id != MODEL_PROVIDER_ACCOUNT_CATALOG_QUERY_SCHEMA_ID
        or type(schema_id) is not str
        or type(max_models) is not int
        or not 1 <= max_models <= _MODEL_PROVIDER_OPTIONS_MAX_OPTIONS
    ):
        raise OpenAIProviderRuntimeError("invalid model provider account catalog query")
    return max_models


def _openai_account_catalog_envelope(
    response: Mapping[str, object],
    *,
    max_models: int,
) -> dict[str, object]:
    if type(response) is not dict or response.get("object") != "list":
        raise OpenAIProviderRuntimeError("provider model catalog was invalid")
    data = response.get("data")
    if type(data) is not list:
        raise OpenAIProviderRuntimeError("provider model catalog was invalid")
    models: list[dict[str, object]] = []
    seen_model_ids: set[str] = set()
    for raw_model in data:
        if type(raw_model) is not dict or raw_model.get("object") != "model":
            raise OpenAIProviderRuntimeError("provider model catalog was invalid")
        model_id = raw_model.get("id")
        if (
            type(model_id) is not str
            or not model_id
            or model_id != model_id.strip()
            or len(model_id) > 255
            or any(0xD800 <= ord(character) <= 0xDFFF for character in model_id)
            or model_id in seen_model_ids
        ):
            raise OpenAIProviderRuntimeError("provider model catalog was invalid")
        seen_model_ids.add(model_id)
        owned_by = raw_model.get("owned_by")
        if owned_by is not None and (
            type(owned_by) is not str
            or not owned_by
            or owned_by != owned_by.strip()
            or len(owned_by) > 255
            or any(0xD800 <= ord(character) <= 0xDFFF for character in owned_by)
        ):
            raise OpenAIProviderRuntimeError("provider model catalog was invalid")
        created_at = raw_model.get("created")
        if created_at is not None and (
            type(created_at) is not int or created_at < 0 or created_at > 9_999_999_999
        ):
            raise OpenAIProviderRuntimeError("provider model catalog was invalid")
        if model_id in OPENAI_INFERENCE_MODELS:
            classification = "recommended"
        elif _openai_responses_model_id_supported(model_id):
            classification = "adapter_supported"
        else:
            classification = "account_available"
        models.append(
            {
                "model_id": model_id,
                "classification": classification,
                "owned_by": owned_by,
                "created_at": created_at,
            }
        )
    classification_order = {
        "recommended": 0,
        "adapter_supported": 1,
        "account_available": 2,
    }
    models.sort(
        key=lambda model: (
            classification_order[model["classification"]],
            model["model_id"],
        )
    )
    return {
        "schema_id": MODEL_PROVIDER_ACCOUNT_CATALOG_SCHEMA_ID,
        "provider_id": OPENAI_PROVIDER_ID,
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "models": tuple(models[:max_models]),
    }


def _openai_responses_model_id_supported(model_id: object) -> bool:
    if type(model_id) is not str:
        return False
    if model_id.startswith(
        (
            "gpt-image-",
            "gpt-audio-",
            "gpt-realtime-",
            "gpt-4o-audio-",
            "gpt-4o-realtime-",
            "gpt-4o-transcribe",
            "gpt-4o-mini-transcribe",
            "gpt-4o-mini-tts",
        )
    ):
        return False
    return model_id.startswith(("gpt-", "o1", "o3", "o4"))


def _openai_embedding_vector_space(
    *,
    context,
    model_request: ModelEmbeddingRequest,
) -> ModelEmbeddingVectorSpace:
    try:
        binding = context.operation_binding_context
        vector_space = binding.vector_space
        if type(vector_space) is not ModelEmbeddingVectorSpace:
            raise TypeError
        sealed = ModelEmbeddingVectorSpace.from_payload(vector_space.payload)
        _validate_openai_embedding_vector_space(
            vector_space=sealed,
            model_id=model_request.requested_model_id,
        )
        return sealed
    except AttributeError, ModelEmbeddingContractValidationError, TypeError, ValueError:
        raise OpenAIProviderRuntimeError("model embedding vector space is unavailable") from None


def _validate_openai_embedding_vector_space(
    *,
    vector_space: ModelEmbeddingVectorSpace,
    model_id: str,
) -> None:
    expected_target = resolve_openai_embedding_target(model_id)
    payload = vector_space.payload
    if (
        payload["provider_id"] != OPENAI_EMBEDDING_PROVIDER_ID
        or payload["provider_plugin_id"] != OPENAI_PLUGIN_ID
        or payload["model_id"] != model_id
        or any(payload[field_name] != value for field_name, value in expected_target.items())
    ):
        raise OpenAIProviderRuntimeError("model embedding vector space is unavailable")


def _model_inference_request(payload):
    blocks = payload.get("input") if isinstance(payload, Mapping) else None
    contextual = (
        isinstance(blocks, Sequence)
        and not isinstance(blocks, str | bytes | bytearray)
        and any(isinstance(block, Mapping) and block.get("type") == "artifact" for block in blocks)
    )
    try:
        return (
            ContextualModelInferenceRequest.from_payload(payload)
            if contextual
            else ModelInferenceRequest.from_payload(payload)
        )
    except (
        ContextualModelInferenceContractValidationError,
        ModelInferenceContractValidationError,
    ):
        raise OpenAIProviderRuntimeError("invalid model inference request") from None


def _openai_request_payload(
    model_request: ModelInferenceRequest | ContextualModelInferenceRequest,
) -> dict[str, object]:
    model_id = selected_model_id(model_request.payload)
    if model_id is None:
        raise OpenAIProviderRuntimeError("selected model id is unavailable")
    if isinstance(model_request, ContextualModelInferenceRequest):
        content: list[dict[str, object]] = []
        for block in model_request.payload["input"]:
            if block["type"] == "text":
                content.append({"type": "input_text", "text": block["text"]})
            elif block["media_type"].startswith("image/"):
                content.append(
                    {
                        "type": "input_image",
                        "image_url": (f"data:{block['media_type']};base64,{block['data']}"),
                    }
                )
            else:
                content.append(
                    {
                        "type": "input_file",
                        "filename": block["display_name"],
                        "file_data": (f"data:{block['media_type']};base64,{block['data']}"),
                    }
                )
        provider_input: object = [{"role": "user", "content": content}]
    else:
        provider_input = "\n\n".join(model_request.text_inputs)
    payload: dict[str, object] = {"model": model_id, "input": provider_input}
    generation = model_request.payload.get("generation")
    if isinstance(generation, Mapping) and "max_output_tokens" in generation:
        payload["max_output_tokens"] = generation["max_output_tokens"]
    return payload


def _openai_embedding_request_payload(
    model_request: ModelEmbeddingRequest,
) -> dict[str, object]:
    if type(model_request) is not ModelEmbeddingRequest:
        raise OpenAIProviderRuntimeError("invalid model embedding request")
    resolve_openai_embedding_target(model_request.requested_model_id)
    return {
        "model": model_request.requested_model_id,
        "input": list(model_request.text_inputs),
        "encoding_format": "float",
    }


def _openai_organization_id(settings: Mapping[str, object]) -> str | None:
    organization_id = settings.get("organization_id")
    if organization_id is None:
        return None
    if (
        not isinstance(organization_id, str)
        or not organization_id
        or organization_id != organization_id.strip()
        or len(organization_id) > 256
        or any(
            not character.isascii() or not (character.isalnum() or character in "-_.")
            for character in organization_id
        )
    ):
        raise OpenAIProviderRuntimeError("invalid OpenAI organization id")
    return organization_id


def _post_openai_json(
    *,
    url: str,
    payload: Mapping[str, object],
    api_key: str,
    organization_id: str | None,
    timeout: int,
) -> Mapping[str, object]:
    _require_openai_endpoint_url(url)
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    if organization_id is not None:
        headers["OpenAI-Organization"] = organization_id
    request = urllib.request.Request(
        url,
        data=json.dumps(dict(payload), separators=(",", ":")).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    raw_body = _run_openai_http_transport_process(request, timeout=timeout)

    try:
        decoded = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OpenAIProviderRuntimeError("provider returned invalid JSON") from exc
    if not isinstance(decoded, Mapping):
        raise OpenAIProviderRuntimeError("provider response was not an object")
    return decoded


def _post_openai_streaming_response(
    *,
    url: str,
    payload: Mapping[str, object],
    api_key: str,
    organization_id: str | None,
    timeout: int,
    context,
) -> Mapping[str, object]:
    _require_openai_endpoint_url(url)
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "Accept": "text/event-stream",
    }
    if organization_id is not None:
        headers["OpenAI-Organization"] = organization_id
    request = urllib.request.Request(
        url,
        data=json.dumps(dict(payload), separators=(",", ":")).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    parser = _OpenAIResponsesStreamParser(context)
    _run_openai_http_transport_process(
        request,
        timeout=timeout,
        on_chunk=parser.feed,
    )
    return parser.finish()


class _OpenAIResponsesStreamParser:
    __slots__ = ("_buffer", "_context", "_response")

    def __init__(self, context) -> None:
        self._buffer = bytearray()
        self._context = context
        self._response: Mapping[str, object] | None = None

    def feed(self, chunk: bytes) -> None:
        if type(chunk) is not bytes or not chunk:
            raise OpenAIProviderRuntimeError("provider returned invalid event stream")
        self._buffer.extend(chunk)
        while True:
            extracted = _extract_sse_event(self._buffer)
            if extracted is None:
                if len(self._buffer) > _OPENAI_MAX_STREAM_EVENT_BYTES:
                    raise OpenAIProviderRuntimeError("provider returned invalid event stream")
                return
            event = _decode_sse_event(extracted)
            if event is None:
                continue
            if self._response is not None:
                raise OpenAIProviderRuntimeError("provider returned invalid event stream")
            event_type = event.get("type")
            if event_type == "response.output_text.delta":
                delta = event.get("delta")
                if type(delta) is not str:
                    raise OpenAIProviderRuntimeError("provider returned invalid event stream")
                _emit_output_text_delta(self._context, delta)
            elif event_type in ("response.completed", "response.incomplete"):
                response = event.get("response")
                if not isinstance(response, Mapping):
                    raise OpenAIProviderRuntimeError("provider returned invalid event stream")
                self._response = dict(response)
            elif event_type in ("error", "response.failed"):
                raise OpenAIProviderRuntimeError("provider response was not successful")

    def finish(self) -> Mapping[str, object]:
        if bytes(self._buffer).strip():
            raise OpenAIProviderRuntimeError("provider returned invalid event stream")
        if self._response is None:
            raise OpenAIProviderRuntimeError("provider stream had no terminal response")
        return self._response


def _extract_sse_event(buffer: bytearray) -> bytes | None:
    separators = tuple(
        (index, separator)
        for separator in (b"\r\n\r\n", b"\n\n")
        if (index := buffer.find(separator)) >= 0
    )
    if not separators:
        return None
    index, separator = min(separators, key=lambda item: item[0])
    event = bytes(buffer[:index])
    del buffer[: index + len(separator)]
    return event


def _decode_sse_event(raw_event: bytes) -> Mapping[str, object] | None:
    data_lines: list[bytes] = []
    for raw_line in raw_event.splitlines():
        if raw_line.startswith(b"data:"):
            data_lines.append(raw_line[5:].lstrip(b" "))
    if not data_lines:
        return None
    raw_data = b"\n".join(data_lines)
    if raw_data == b"[DONE]":
        return None
    try:
        decoded = json.loads(raw_data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OpenAIProviderRuntimeError("provider returned invalid event stream") from exc
    if not isinstance(decoded, Mapping):
        raise OpenAIProviderRuntimeError("provider returned invalid event stream")
    return decoded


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
                raise OpenAIProviderRuntimeError("provider returned invalid event stream")
            remaining = remaining[len(piece) :]
        context.emit_activity("output_text_delta", {"text": piece})


def _get_openai_json(
    *,
    url: str,
    api_key: str,
    organization_id: str | None,
    timeout: int,
    max_response_bytes: int,
) -> Mapping[str, object]:
    _require_openai_endpoint_url(url)
    headers = {"Authorization": f"Bearer {api_key}"}
    if organization_id is not None:
        headers["OpenAI-Organization"] = organization_id
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        raw_body = _run_openai_http_transport_process(
            request,
            timeout=timeout,
            max_response_bytes=max_response_bytes,
        )
    except OpenAIHttpTransportError as exc:
        raise OpenAIProviderRuntimeError(str(exc)) from None
    try:
        decoded = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OpenAIProviderRuntimeError("provider returned invalid JSON") from exc
    if type(decoded) is not dict:
        raise OpenAIProviderRuntimeError("provider response was not an object")
    return decoded


def _require_openai_endpoint_url(value: object) -> None:
    if (
        value not in (OPENAI_RESPONSES_URL, OPENAI_EMBEDDINGS_URL, OPENAI_MODELS_URL)
        or type(value) is not str
    ):
        raise OpenAIHttpTransportError("transport_failed")
    parsed = urllib.parse.urlsplit(value)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "api.openai.com"
        or parsed.port is not None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise OpenAIHttpTransportError("transport_failed")


def _read_openai_response_body(
    response,
    *,
    max_bytes: int | None = None,
) -> bytes:
    if max_bytes is None:
        max_bytes = OPENAI_MAX_RESPONSE_BYTES
    raw_body = response.read(max_bytes + 1)
    if not isinstance(raw_body, bytes):
        raise OpenAIProviderRuntimeError("provider response body was invalid")
    if len(raw_body) > max_bytes:
        raise OpenAIProviderRuntimeError("provider response exceeded size limit")
    return raw_body


def _model_embedding_response_from_openai_response(
    response: Mapping[str, object],
    *,
    model_request: ModelEmbeddingRequest,
    vector_space: ModelEmbeddingVectorSpace,
) -> Mapping[str, object]:
    try:
        return _translate_openai_embedding_response(
            response=response,
            model_request=model_request,
            vector_space=vector_space,
        )
    except OpenAIProviderRuntimeError:
        raise
    except Exception:
        raise OpenAIProviderRuntimeError("provider embedding response translation failed") from None


def _translate_openai_embedding_response(
    *,
    response: Mapping[str, object],
    model_request: ModelEmbeddingRequest,
    vector_space: ModelEmbeddingVectorSpace,
) -> Mapping[str, object]:
    if type(model_request) is not ModelEmbeddingRequest:
        raise OpenAIProviderRuntimeError("provider embedding response translation failed")
    if type(vector_space) is not ModelEmbeddingVectorSpace:
        raise OpenAIProviderRuntimeError("provider embedding response translation failed")
    _validate_openai_embedding_vector_space(
        vector_space=vector_space,
        model_id=model_request.requested_model_id,
    )
    if type(response) is not dict or response.get("object") != "list":
        raise OpenAIProviderRuntimeError("provider embedding response translation failed")
    if response.get("model") != model_request.requested_model_id:
        raise OpenAIProviderRuntimeError("provider embedding response translation failed")

    data = response.get("data")
    input_count = len(model_request.text_inputs)
    if type(data) is not list or len(data) != input_count:
        raise OpenAIProviderRuntimeError("provider embedding response translation failed")

    dimensions = vector_space.dimensions
    ordered_vectors: list[str | None] = [None] * input_count
    for item in data:
        if type(item) is not dict or item.get("object") != "embedding":
            raise OpenAIProviderRuntimeError("provider embedding response translation failed")
        index = item.get("index")
        if type(index) is not int or not 0 <= index < input_count:
            raise OpenAIProviderRuntimeError("provider embedding response translation failed")
        if ordered_vectors[index] is not None:
            raise OpenAIProviderRuntimeError("provider embedding response translation failed")
        ordered_vectors[index] = _pack_openai_embedding_vector(
            item.get("embedding"),
            dimensions=dimensions,
        )

    if any(vector is None for vector in ordered_vectors):
        raise OpenAIProviderRuntimeError("provider embedding response translation failed")
    translated = {
        "schema_version": 1,
        "vectors": [{"data": vector} for vector in ordered_vectors],
        "vector_space": dict(vector_space.payload),
    }
    try:
        contract_response = ModelEmbeddingResponse.from_payload(translated)
        return validate_model_embed_response_for_vector_space(
            model_request,
            contract_response,
            vector_space,
        ).payload
    except ModelEmbeddingContractValidationError:
        raise OpenAIProviderRuntimeError("provider embedding response translation failed") from None


def _pack_openai_embedding_vector(value, *, dimensions: int) -> str:
    if type(value) is not list or len(value) != dimensions:
        raise OpenAIProviderRuntimeError("provider embedding response translation failed")
    float32_values: list[float] = []
    has_nonzero_value = False
    for raw_item in value:
        if type(raw_item) not in {int, float}:
            raise OpenAIProviderRuntimeError("provider embedding response translation failed")
        try:
            item = float(raw_item)
            if not math.isfinite(item):
                raise ValueError
            encoded = struct.pack("<f", item)
            float32_item = struct.unpack("<f", encoded)[0]
        except OverflowError, struct.error, ValueError:
            raise OpenAIProviderRuntimeError(
                "provider embedding response translation failed"
            ) from None
        if not math.isfinite(float32_item):
            raise OpenAIProviderRuntimeError("provider embedding response translation failed")
        has_nonzero_value = has_nonzero_value or float32_item != 0.0
        float32_values.append(float32_item)
    if not has_nonzero_value:
        raise OpenAIProviderRuntimeError("provider embedding response translation failed")
    norm = math.sqrt(math.fsum(item * item for item in float32_values))
    if not math.isfinite(norm) or norm <= 0.0:
        raise OpenAIProviderRuntimeError("provider embedding response translation failed")
    try:
        packed = b"".join(struct.pack("<f", item / norm) for item in float32_values)
    except OverflowError, struct.error:
        raise OpenAIProviderRuntimeError("provider embedding response translation failed") from None
    return base64.b64encode(packed).decode("ascii")


def _model_response_from_openai_response(
    response: Mapping[str, object],
    *,
    request_schema_id: str = MODEL_INFER_REQUEST_SCHEMA_ID,
) -> Mapping[str, object]:
    stop_reason = _openai_stop_reason(response)
    text = _aggregate_output_text(
        response,
        allow_empty=stop_reason in ("max_output_tokens", "provider_stopped"),
    )
    payload = {
        "schema_version": 1,
        "output": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "usage": {},
        "provider_trace": {
            "provider_id": OPENAI_PROVIDER_ID,
            "provider_plugin_id": OPENAI_PLUGIN_ID,
            "request_schema": request_schema_id,
            "response_schema": MODEL_INFER_RESPONSE_SCHEMA_ID,
        },
    }
    try:
        return ModelInferenceResponse.from_payload(payload).payload
    except ModelInferenceContractValidationError as exc:
        raise OpenAIProviderRuntimeError("provider response translation failed") from exc


def _openai_stop_reason(response: Mapping[str, object]) -> str:
    status = response.get("status")
    if status == "completed":
        return "complete"
    if status != "incomplete":
        raise OpenAIProviderRuntimeError("provider response status was not successful")

    incomplete_details = response.get("incomplete_details")
    if not isinstance(incomplete_details, Mapping):
        raise OpenAIProviderRuntimeError("provider response status was not successful")
    reason = incomplete_details.get("reason")
    if reason in ("max_output_tokens", "max_tokens"):
        return "max_output_tokens"
    if reason == "content_filter":
        return "provider_stopped"
    raise OpenAIProviderRuntimeError("provider response status was not successful")


def _aggregate_output_text(
    response: Mapping[str, object],
    *,
    allow_empty: bool = False,
) -> str:
    output_items = response.get("output")
    if not isinstance(output_items, list):
        raise OpenAIProviderRuntimeError("provider response missing output")
    texts: list[str] = []
    for output_item in output_items:
        if not isinstance(output_item, Mapping):
            continue
        content_items = output_item.get("content")
        if not isinstance(content_items, list):
            continue
        for content_item in content_items:
            if not isinstance(content_item, Mapping):
                continue
            if content_item.get("type") != "output_text":
                continue
            text = content_item.get("text")
            if isinstance(text, str) and text:
                texts.append(text)
    if not texts:
        if allow_empty and not output_items:
            return ""
        raise OpenAIProviderRuntimeError("provider response contained no output text")
    return "\n".join(texts)


def register(context) -> None:
    context.provide_capability(
        provider_id=OPENAI_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_infer,
    )
    context.declare_provider_contract(
        provider_id=OPENAI_PROVIDER_ID,
        steward_plugin_id=MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_INFER_CONTRACT_ID,
        contract_digest=MODEL_INFER_CONTRACT_DIGEST,
    )
    context.declare_provider_contract(
        provider_id=OPENAI_PROVIDER_ID,
        steward_plugin_id=MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        contract_digest=MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    )
    context.declare_model_inference_authority(
        provider_id=OPENAI_PROVIDER_ID,
        provider_class=OPENAI_PROVIDER_CLASS,
        data_egress_class=OPENAI_DATA_EGRESS_CLASS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
    )
    context.declare_model_provider_options(
        provider_id=OPENAI_PROVIDER_ID,
        resolver=resolve_openai_inference_options,
    )
    context.declare_model_provider_account_catalog(
        provider_id=OPENAI_PROVIDER_ID,
        resolver=resolve_openai_account_catalog,
    )
    context.provide_capability(
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_embed,
    )
    context.declare_provider_contract(
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        steward_plugin_id=MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_EMBED_CONTRACT_ID,
        contract_digest=MODEL_EMBED_CONTRACT_DIGEST,
    )
    context.declare_model_embedding_authority(
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        provider_class=OPENAI_PROVIDER_CLASS,
        data_egress_class=OPENAI_DATA_EGRESS_CLASS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
    )
    context.declare_model_provider_options(
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        resolver=resolve_openai_embedding_options,
    )
