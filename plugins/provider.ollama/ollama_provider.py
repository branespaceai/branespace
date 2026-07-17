from __future__ import annotations

import base64
import http.client
import json
import math
import struct
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from time import monotonic
from typing import Any

from branespace.kernel.domain.model_embedding import (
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
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
    selected_model_id,
)

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_PROVIDER_CLASS = "local_runtime"
OLLAMA_DATA_EGRESS_CLASS = "local_process"
OLLAMA_DEFAULT_BASE_URL = "http://localhost:11434/api"
OLLAMA_GENERATE_TIMEOUT_SECONDS = 30
OLLAMA_EMBED_COLD_START_TIMEOUT_SECONDS = 120
OLLAMA_METADATA_TIMEOUT_SECONDS = 10
OLLAMA_OPTIONS_DISCOVERY_TIMEOUT_SECONDS = 30
OLLAMA_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
OLLAMA_EMBEDDING_PREPROCESSING_ID = "ollama.embedding.raw_text.v1"
MODEL_PROVIDER_OPTIONS_SCHEMA_ID = "model.provider_options.v1"
MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.models"
MODEL_INFER_CONTRACT_ID = "model.infer.v1"
MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)
_LOOPBACK_HOSTS = frozenset(("localhost", "127.0.0.1", "::1"))
_MODEL_PROVIDER_OPTIONS_MAX_OPTIONS = 256
_OLLAMA_MAX_CATALOG_MODELS = 256
_LOWER_HEX = frozenset("0123456789abcdef")


class OllamaProviderRuntimeError(RuntimeError):
    """Raised for sanitized Ollama provider runtime failures."""


class _RejectOllamaRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        file_pointer.close()
        raise OllamaProviderRuntimeError("provider HTTP failure")


def handle_model_infer(request, context):
    model_request = ModelInferenceRequest.from_payload(request.payload)
    model_id = selected_model_id(model_request.payload)
    if model_id is None:
        raise OllamaProviderRuntimeError("selected model id is unavailable")
    connection = context.require_default_connection(OLLAMA_CONNECTION_TYPE_ID)
    base_url = _ollama_base_url(connection.settings)
    _require_current_ollama_local_model(
        base_url=base_url,
        model_id=model_id,
        required_capability="completion",
    )
    provider_payload = _ollama_request_payload(model_request, settings=connection.settings)
    provider_response = _post_ollama_json(
        url=f"{base_url}/generate",
        payload=provider_payload,
        timeout=OLLAMA_GENERATE_TIMEOUT_SECONDS,
    )
    return _model_response_from_ollama_response(
        provider_response,
        expected_model_id=model_id,
    )


def handle_model_embed(request, context):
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
    _require_current_ollama_embedding_target(
        base_url=base_url,
        model_id=model_request.requested_model_id,
        vector_space=vector_space,
    )
    provider_response = _post_ollama_json(
        url=f"{base_url}/embed",
        payload=_ollama_embedding_request_payload(model_request),
        timeout=OLLAMA_EMBED_COLD_START_TIMEOUT_SECONDS,
    )
    _require_current_ollama_embedding_revision(
        base_url=base_url,
        model_id=model_request.requested_model_id,
        vector_space=vector_space,
    )
    return _model_embedding_response_from_ollama_response(
        provider_response,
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

    provisional_options: list[tuple[dict[str, object], str]] = []
    for model_id, digest in candidates:
        show_response = _post_ollama_json(
            url=f"{base_url}/show",
            payload={"model": model_id},
            timeout=_ollama_metadata_timeout(discovery_deadline),
        )
        _require_ollama_metadata_deadline(discovery_deadline)
        _validate_ollama_local_model_details(show_response)
        capabilities = _ollama_model_capabilities(show_response)
        available = required_capability in capabilities
        resolved_target = None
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
        if requested_model_id is not None:
            if not available:
                _require_ollama_metadata_deadline(discovery_deadline)
                return _ollama_model_options_envelope(
                    provider_id=provider_id,
                    capability_name=capability_name,
                    options=(option,),
                )
            provisional_options.append((option, digest))
            break
        if available:
            provisional_options.append((option, digest))
            if len(provisional_options) == max_options:
                break

    if not provisional_options:
        _require_ollama_metadata_deadline(discovery_deadline)
        return _ollama_model_options_envelope(
            provider_id=provider_id,
            capability_name=capability_name,
            options=(),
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


def _ollama_model_options_envelope(
    *,
    provider_id: str,
    capability_name: str,
    options: tuple[dict[str, object], ...],
) -> dict[str, object]:
    return {
        "schema_id": MODEL_PROVIDER_OPTIONS_SCHEMA_ID,
        "provider_id": provider_id,
        "capability_name": capability_name,
        "options": options,
    }


def _ollama_model_options_query(query) -> tuple[str | None, int]:
    try:
        requested_model_id = query.requested_model_id
        max_options = query.max_options
    except AttributeError:
        raise OllamaProviderRuntimeError("invalid model provider options query") from None
    if type(max_options) is not int or not 1 <= max_options <= _MODEL_PROVIDER_OPTIONS_MAX_OPTIONS:
        raise OllamaProviderRuntimeError("invalid model provider options query")
    if requested_model_id is not None:
        _require_ollama_identifier(
            requested_model_id,
            error_message="invalid model provider options query",
        )
    return requested_model_id, max_options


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


def _ollama_catalog_entries(response: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    if type(response) is not dict or set(response) != {"models"}:
        raise OllamaProviderRuntimeError("provider model options response was invalid")
    raw_models = response["models"]
    if type(raw_models) is not list or len(raw_models) > _OLLAMA_MAX_CATALOG_MODELS:
        raise OllamaProviderRuntimeError("provider model options response was invalid")

    catalog: list[tuple[str, str]] = []
    seen_model_ids: set[str] = set()
    for raw_model in raw_models:
        if type(raw_model) is not dict:
            raise OllamaProviderRuntimeError("provider model options response was invalid")
        if _has_ollama_remote_model_reference(raw_model):
            raise OllamaProviderRuntimeError("provider model options response was invalid")
        model_id = _require_ollama_identifier(
            raw_model.get("model"),
            error_message="provider model options response was invalid",
        )
        if _has_ollama_explicit_cloud_source(model_id):
            continue
        if raw_model.get("name") != model_id or model_id in seen_model_ids:
            raise OllamaProviderRuntimeError("provider model options response was invalid")
        digest = _require_ollama_model_digest(raw_model.get("digest"))
        seen_model_ids.add(model_id)
        catalog.append((model_id, digest))
    return tuple(sorted(catalog, key=lambda entry: entry[0]))


def _ollama_exact_model_digest(
    response: Mapping[str, object],
    *,
    model_id: str,
) -> str | None:
    if _has_ollama_explicit_cloud_source(model_id):
        return None
    if type(response) is not dict or set(response) != {"models"}:
        raise OllamaProviderRuntimeError("provider model options response was invalid")
    raw_models = response["models"]
    if type(raw_models) is not list:
        raise OllamaProviderRuntimeError("provider model options response was invalid")

    selected_entries = [
        raw_model
        for raw_model in raw_models
        if type(raw_model) is dict and raw_model.get("model") == model_id
    ]
    if not selected_entries:
        return None
    if len(selected_entries) != 1:
        raise OllamaProviderRuntimeError("provider model options response was invalid")
    selected = selected_entries[0]
    if _has_ollama_remote_model_reference(selected):
        return None
    if selected.get("name") != model_id:
        raise OllamaProviderRuntimeError("provider model options response was invalid")
    return _require_ollama_model_digest(selected.get("digest"))


def _has_ollama_explicit_cloud_source(model_id: str) -> bool:
    separator_index = model_id.rfind(":")
    if separator_index < 0:
        return False
    suffix_raw = model_id[separator_index + 1 :].strip()
    suffix = suffix_raw.casefold()
    return suffix == "cloud" or ("/" not in suffix_raw and suffix.endswith("-cloud"))


def _validate_ollama_local_model_details(response: Mapping[str, object]) -> None:
    if type(response) is not dict or _has_ollama_remote_model_reference(response):
        raise OllamaProviderRuntimeError("provider model details were invalid")


def _has_ollama_remote_model_reference(value: Mapping[str, object]) -> bool:
    return any(
        field_name in value and value[field_name] not in (None, "")
        for field_name in ("remote_model", "remote_host")
    )


def _ollama_model_capabilities(response: Mapping[str, object]) -> frozenset[str]:
    if type(response) is not dict:
        raise OllamaProviderRuntimeError("provider model details were invalid")
    raw_capabilities = response.get("capabilities")
    if type(raw_capabilities) is not list or len(raw_capabilities) > 32:
        raise OllamaProviderRuntimeError("provider model details were invalid")
    capabilities: set[str] = set()
    for raw_capability in raw_capabilities:
        capability = _require_ollama_identifier(
            raw_capability,
            error_message="provider model details were invalid",
        )
        if capability in capabilities:
            raise OllamaProviderRuntimeError("provider model details were invalid")
        capabilities.add(capability)
    return frozenset(capabilities)


def _ollama_embedding_target(
    *,
    digest: str,
    show_response: Mapping[str, object],
) -> dict[str, object]:
    model_info = show_response.get("model_info")
    if type(model_info) is not dict:
        raise OllamaProviderRuntimeError("provider model details were invalid")
    architecture = _require_ollama_identifier(
        model_info.get("general.architecture"),
        error_message="provider model details were invalid",
    )
    dimensions = model_info.get(f"{architecture}.embedding_length")
    if type(dimensions) is not int or not 1 <= dimensions <= 8_192:
        raise OllamaProviderRuntimeError("provider model details were invalid")
    return {
        "revision_kind": "immutable",
        "revision_id": f"sha256:{_require_ollama_model_digest(digest)}",
        "dimensions": dimensions,
        "query_preprocessing_id": OLLAMA_EMBEDDING_PREPROCESSING_ID,
        "document_preprocessing_id": OLLAMA_EMBEDDING_PREPROCESSING_ID,
        "normalization": "unit_l2",
    }


def _require_ollama_identifier(value: Any, *, error_message: str) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value) > 255
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise OllamaProviderRuntimeError(error_message)
    return value


def _require_ollama_model_digest(value: Any) -> str:
    if not _is_ollama_model_digest(value):
        raise OllamaProviderRuntimeError("provider model options response was invalid")
    return value


def _is_ollama_model_digest(value: Any) -> bool:
    return type(value) is str and len(value) == 64 and all(item in _LOWER_HEX for item in value)


def _require_current_ollama_embedding_revision(
    *,
    base_url: str,
    model_id: str,
    vector_space: ModelEmbeddingVectorSpace,
) -> None:
    expected_revision = vector_space.payload["revision_id"]
    current_digest = _ollama_exact_model_digest(
        _get_ollama_json(
            url=f"{base_url}/tags",
            timeout=OLLAMA_METADATA_TIMEOUT_SECONDS,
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
) -> tuple[str, Mapping[str, object]]:
    digest = _ollama_exact_model_digest(
        _get_ollama_json(
            url=f"{base_url}/tags",
            timeout=OLLAMA_METADATA_TIMEOUT_SECONDS,
        ),
        model_id=model_id,
    )
    if digest is None:
        raise OllamaProviderRuntimeError("provider model is unavailable")
    if expected_revision is not None and f"sha256:{digest}" != expected_revision:
        raise OllamaProviderRuntimeError("provider model revision changed")

    show_response = _post_ollama_json(
        url=f"{base_url}/show",
        payload={"model": model_id},
        timeout=OLLAMA_METADATA_TIMEOUT_SECONDS,
    )
    _validate_ollama_local_model_details(show_response)
    if required_capability not in _ollama_model_capabilities(show_response):
        raise OllamaProviderRuntimeError("provider model is unavailable")

    current_digest = _ollama_exact_model_digest(
        _get_ollama_json(
            url=f"{base_url}/tags",
            timeout=OLLAMA_METADATA_TIMEOUT_SECONDS,
        ),
        model_id=model_id,
    )
    if current_digest != digest:
        raise OllamaProviderRuntimeError("provider model revision changed")
    return digest, show_response


def _require_current_ollama_embedding_target(
    *,
    base_url: str,
    model_id: str,
    vector_space: ModelEmbeddingVectorSpace,
) -> None:
    digest, show_response = _require_current_ollama_local_model(
        base_url=base_url,
        model_id=model_id,
        required_capability="embedding",
        expected_revision=vector_space.payload["revision_id"],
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


def _ollama_request_payload(
    model_request: ModelInferenceRequest,
    *,
    settings: Mapping[str, Any],
) -> dict[str, object]:
    model_id = selected_model_id(model_request.payload)
    if model_id is None:
        raise OllamaProviderRuntimeError("selected model id is unavailable")
    payload: dict[str, object] = {
        "model": model_id,
        "prompt": "\n\n".join(model_request.text_inputs),
        "stream": False,
    }

    options: dict[str, object] = {}
    generation = model_request.payload.get("generation")
    if isinstance(generation, Mapping) and "max_output_tokens" in generation:
        options["num_predict"] = generation["max_output_tokens"]
    if "temperature" in settings:
        options["temperature"] = _bounded_number_option(
            settings["temperature"],
            minimum=0,
            maximum=2,
            minimum_exclusive=False,
        )
    if "top_p" in settings:
        options["top_p"] = _bounded_number_option(
            settings["top_p"],
            minimum=0,
            maximum=1,
            minimum_exclusive=True,
        )
    if options:
        payload["options"] = options
    return payload


def _ollama_embedding_request_payload(
    model_request: ModelEmbeddingRequest,
) -> dict[str, object]:
    if type(model_request) is not ModelEmbeddingRequest:
        raise OllamaProviderRuntimeError("invalid model embedding request")
    return {
        "model": model_request.requested_model_id,
        "input": list(model_request.text_inputs),
        "truncate": False,
    }


def _ollama_embedding_vector_space(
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
        _validate_ollama_embedding_vector_space(
            vector_space=sealed,
            model_id=model_request.requested_model_id,
        )
        return sealed
    except AttributeError, ModelEmbeddingContractValidationError, TypeError, ValueError:
        raise OllamaProviderRuntimeError("model embedding vector space is unavailable") from None


def _validate_ollama_embedding_vector_space(
    *,
    vector_space: ModelEmbeddingVectorSpace,
    model_id: str,
) -> None:
    payload = vector_space.payload
    revision_id = payload["revision_id"]
    if (
        payload["provider_id"] != OLLAMA_EMBEDDING_PROVIDER_ID
        or payload["provider_plugin_id"] != OLLAMA_PLUGIN_ID
        or payload["model_id"] != model_id
        or payload["revision_kind"] != "immutable"
        or type(revision_id) is not str
        or not revision_id.startswith("sha256:")
        or not _is_ollama_model_digest(revision_id.removeprefix("sha256:"))
        or payload["query_preprocessing_id"] != OLLAMA_EMBEDDING_PREPROCESSING_ID
        or payload["document_preprocessing_id"] != OLLAMA_EMBEDDING_PREPROCESSING_ID
        or payload["normalization"] != "unit_l2"
    ):
        raise OllamaProviderRuntimeError("model embedding vector space is unavailable")


def _bounded_number_option(
    value: Any,
    *,
    minimum: float,
    maximum: float,
    minimum_exclusive: bool,
) -> int | float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise OllamaProviderRuntimeError("invalid provider option")
    if minimum_exclusive:
        if value <= minimum:
            raise OllamaProviderRuntimeError("invalid provider option")
    elif value < minimum:
        raise OllamaProviderRuntimeError("invalid provider option")
    if value > maximum:
        raise OllamaProviderRuntimeError("invalid provider option")
    return value


def _ollama_base_url(settings: Mapping[str, Any]) -> str:
    raw_url = settings.get("base_url", OLLAMA_DEFAULT_BASE_URL)
    if not isinstance(raw_url, str):
        raise OllamaProviderRuntimeError("invalid local Ollama base URL")
    try:
        parsed = urllib.parse.urlsplit(raw_url)
        port = parsed.port
    except ValueError as exc:
        raise OllamaProviderRuntimeError("invalid local Ollama base URL") from exc

    hostname = parsed.hostname
    if (
        parsed.scheme != "http"
        or hostname not in _LOOPBACK_HOSTS
        or port is None
        or port < 1
        or port > 65535
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/", "/api")
    ):
        raise OllamaProviderRuntimeError("invalid local Ollama base URL")

    if hostname == "::1":
        return f"http://[::1]:{port}/api"
    return f"http://{hostname}:{port}/api"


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
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _RejectOllamaRedirects(),
        )
        with opener.open(request, timeout=timeout) as response:
            raw_body = _read_ollama_response_body(response)
    except TimeoutError as exc:
        raise OllamaProviderRuntimeError("provider timeout") from exc
    except urllib.error.HTTPError as exc:
        try:
            exc.close()
        finally:
            raise OllamaProviderRuntimeError("provider HTTP failure") from exc
    except urllib.error.URLError as exc:
        raise OllamaProviderRuntimeError("provider network failure") from exc
    except http.client.HTTPException as exc:
        raise OllamaProviderRuntimeError("provider network failure") from exc
    except OSError as exc:
        raise OllamaProviderRuntimeError("provider network failure") from exc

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


def _model_embedding_response_from_ollama_response(
    response: Mapping[str, object],
    *,
    model_request: ModelEmbeddingRequest,
    vector_space: ModelEmbeddingVectorSpace,
) -> Mapping[str, object]:
    try:
        return _translate_ollama_embedding_response(
            response=response,
            model_request=model_request,
            vector_space=vector_space,
        )
    except OllamaProviderRuntimeError:
        raise
    except Exception:
        raise OllamaProviderRuntimeError("provider embedding response translation failed") from None


def _translate_ollama_embedding_response(
    *,
    response: Mapping[str, object],
    model_request: ModelEmbeddingRequest,
    vector_space: ModelEmbeddingVectorSpace,
) -> Mapping[str, object]:
    if type(model_request) is not ModelEmbeddingRequest:
        raise OllamaProviderRuntimeError("provider embedding response translation failed")
    if type(vector_space) is not ModelEmbeddingVectorSpace:
        raise OllamaProviderRuntimeError("provider embedding response translation failed")
    _validate_ollama_embedding_vector_space(
        vector_space=vector_space,
        model_id=model_request.requested_model_id,
    )
    if (
        type(response) is not dict
        or response.get("model") != model_request.requested_model_id
        or _has_ollama_remote_model_reference(response)
    ):
        raise OllamaProviderRuntimeError("provider embedding response translation failed")
    embeddings = response.get("embeddings")
    if type(embeddings) is not list or len(embeddings) != len(model_request.text_inputs):
        raise OllamaProviderRuntimeError("provider embedding response translation failed")

    dimensions = vector_space.dimensions
    translated = {
        "schema_version": 1,
        "vectors": [
            {"data": _pack_ollama_embedding_vector(vector, dimensions=dimensions)}
            for vector in embeddings
        ],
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
        raise OllamaProviderRuntimeError("provider embedding response translation failed") from None


def _pack_ollama_embedding_vector(value: Any, *, dimensions: int) -> str:
    if type(value) is not list or len(value) != dimensions:
        raise OllamaProviderRuntimeError("provider embedding response translation failed")
    float32_values: list[float] = []
    has_nonzero_value = False
    for raw_item in value:
        if type(raw_item) not in {int, float}:
            raise OllamaProviderRuntimeError("provider embedding response translation failed")
        try:
            item = float(raw_item)
            if not math.isfinite(item):
                raise ValueError
            encoded = struct.pack("<f", item)
            float32_item = struct.unpack("<f", encoded)[0]
        except OverflowError, struct.error, ValueError:
            raise OllamaProviderRuntimeError(
                "provider embedding response translation failed"
            ) from None
        if not math.isfinite(float32_item):
            raise OllamaProviderRuntimeError("provider embedding response translation failed")
        has_nonzero_value = has_nonzero_value or float32_item != 0.0
        float32_values.append(float32_item)
    if not has_nonzero_value:
        raise OllamaProviderRuntimeError("provider embedding response translation failed")
    norm = math.sqrt(math.fsum(item * item for item in float32_values))
    if not math.isfinite(norm) or norm <= 0.0:
        raise OllamaProviderRuntimeError("provider embedding response translation failed")
    try:
        packed = b"".join(struct.pack("<f", item / norm) for item in float32_values)
    except OverflowError, struct.error:
        raise OllamaProviderRuntimeError("provider embedding response translation failed") from None
    return base64.b64encode(packed).decode("ascii")


def _model_response_from_ollama_response(
    response: Mapping[str, object],
    *,
    expected_model_id: str,
) -> Mapping[str, object]:
    if (
        type(response) is not dict
        or response.get("model") != expected_model_id
        or _has_ollama_remote_model_reference(response)
    ):
        raise OllamaProviderRuntimeError("provider response model was invalid")
    stop_reason = _ollama_stop_reason(response)
    text = response.get("response")
    if not isinstance(text, str) or not text:
        raise OllamaProviderRuntimeError("provider response contained no output text")
    payload = {
        "schema_version": 1,
        "output": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "usage": {},
        "provider_trace": {
            "provider_id": OLLAMA_PROVIDER_ID,
            "provider_plugin_id": OLLAMA_PLUGIN_ID,
            "request_schema": MODEL_INFER_REQUEST_SCHEMA_ID,
            "response_schema": MODEL_INFER_RESPONSE_SCHEMA_ID,
        },
    }
    try:
        return ModelInferenceResponse.from_payload(payload).payload
    except ModelInferenceContractValidationError as exc:
        raise OllamaProviderRuntimeError("provider response translation failed") from exc


def _ollama_stop_reason(response: Mapping[str, object]) -> str:
    if response.get("done") is not True:
        raise OllamaProviderRuntimeError("provider response was not terminal")
    done_reason = response.get("done_reason")
    if (
        not isinstance(done_reason, str)
        or not done_reason
        or done_reason != done_reason.strip()
        or any(0xD800 <= ord(character) <= 0xDFFF for character in done_reason)
    ):
        raise OllamaProviderRuntimeError("provider response stop reason was invalid")
    return "complete" if done_reason == "stop" else "provider_stopped"


def register(context) -> None:
    context.provide_capability(
        provider_id=OLLAMA_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_infer,
    )
    context.declare_provider_contract(
        provider_id=OLLAMA_PROVIDER_ID,
        steward_plugin_id=MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_INFER_CONTRACT_ID,
        contract_digest=MODEL_INFER_CONTRACT_DIGEST,
    )
    context.declare_model_inference_authority(
        provider_id=OLLAMA_PROVIDER_ID,
        provider_class=OLLAMA_PROVIDER_CLASS,
        data_egress_class=OLLAMA_DATA_EGRESS_CLASS,
        connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
    )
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
