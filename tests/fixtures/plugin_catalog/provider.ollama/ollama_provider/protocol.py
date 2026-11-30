"""Provider-local request and response codecs; no transport or retained state."""

from __future__ import annotations

import base64
import binascii
import json
import math
import struct
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from typing import Any

from branespace.plugin_api.contracts.models.embed_v1 import (
    ModelEmbeddingContractValidationError,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
    ModelEmbeddingVectorSpace,
    validate_model_embed_response_for_vector_space,
)
from branespace.plugin_api.contracts.models.infer_contextual_v1 import (
    ContextualModelInferenceContractValidationError,
    ContextualModelInferenceRequest,
)
from branespace.plugin_api.contracts.models.infer_v1 import (
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
    selected_model_id,
)
from ollama_provider.embedding import context_length, preprocessing_id, preprocessing_limit

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
OLLAMA_DEFAULT_BASE_URL = "http://localhost:11434/api"
_LOOPBACK_HOSTS = frozenset(("localhost", "127.0.0.1", "::1"))
_LOWER_HEX = frozenset("0123456789abcdef")
MODEL_PROVIDER_OPTIONS_SCHEMA_ID = "model.provider_options.v1"
_MODEL_PROVIDER_OPTIONS_MAX_OPTIONS = 256
_OLLAMA_MAX_CATALOG_MODELS = 256
_OLLAMA_MAX_OUTPUT_TOKENS = (1 << 63) - 1
_OLLAMA_CONTEXTUAL_TEXT_PROMPT_MAX_UTF8_BYTES = 256 * 1024
_TEXT_ARTIFACT_FRAME_BEGIN = "----- BEGIN BRANESPACE UTF-8 ARTIFACT -----"
_TEXT_ARTIFACT_FRAME_END = "----- END BRANESPACE UTF-8 ARTIFACT -----"


class OllamaProviderRuntimeError(RuntimeError):
    """Raised for sanitized Ollama provider runtime failures."""


class _OllamaRequestRejected(ValueError):
    """Raised only before generation dispatch for invalid local inference input."""


class _OllamaResourceUnavailable(OllamaProviderRuntimeError):
    """Raised before generation dispatch when the selected local model cannot run."""


class _OllamaModelInput:
    __slots__ = ("images", "prompt")

    def __init__(self, *, prompt: str, images: tuple[str, ...]) -> None:
        if (
            type(prompt) is not str
            or type(images) is not tuple
            or any(type(image) is not str for image in images)
        ):
            raise TypeError("invalid Ollama model input")
        self.prompt = prompt
        self.images = images


def _has_ollama_remote_model_reference(value: Mapping[str, object]) -> bool:
    return any(
        field_name in value and value[field_name] not in (None, "")
        for field_name in ("remote_model", "remote_host")
    )


def _is_ollama_model_digest(value: Any) -> bool:
    return type(value) is str and len(value) == 64 and all(item in _LOWER_HEX for item in value)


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
        raise _OllamaRequestRejected("invalid model inference request") from None


def _ollama_request_payload(
    model_request: ModelInferenceRequest | ContextualModelInferenceRequest,
    *,
    settings: Mapping[str, Any],
    model_input: _OllamaModelInput | None = None,
) -> dict[str, object]:
    model_id = selected_model_id(model_request.payload)
    if model_id is None:
        raise OllamaProviderRuntimeError("selected model id is unavailable")
    exact_model_input = _ollama_model_input(model_request) if model_input is None else model_input
    if type(exact_model_input) is not _OllamaModelInput:
        raise OllamaProviderRuntimeError("invalid model inference request")
    payload: dict[str, object] = {
        "model": model_id,
        "prompt": exact_model_input.prompt,
        "stream": False,
    }
    if exact_model_input.images:
        payload["images"] = list(exact_model_input.images)

    options: dict[str, object] = {}
    if "num_ctx" in settings:
        size = settings["num_ctx"]
        if type(size) is not int or size <= 0:
            raise _OllamaRequestRejected("invalid runtime context allocation")
        options["num_ctx"] = size
    max_output_tokens = _ollama_max_output_tokens(model_request)
    if max_output_tokens is not None:
        options["num_predict"] = max_output_tokens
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


def _ollama_model_input(
    model_request: ModelInferenceRequest | ContextualModelInferenceRequest,
) -> _OllamaModelInput:
    if type(model_request) not in (ModelInferenceRequest, ContextualModelInferenceRequest):
        raise OllamaProviderRuntimeError("invalid model inference request")
    prompt_parts: list[str] = []
    images: list[str] = []
    has_text_artifact = False
    for block in model_request.payload["input"]:
        if block["type"] == "text":
            prompt_parts.append(block["text"])
            continue
        media_type = block["media_type"]
        if media_type.startswith("image/"):
            images.append(block["data"])
            continue
        if not media_type.startswith("text/"):
            raise _OllamaRequestRejected("contextual artifact media type is unsupported")
        has_text_artifact = True
        try:
            raw_content = base64.b64decode(block["data"], validate=True)
            content = raw_content.decode("utf-8")
        except binascii.Error, UnicodeDecodeError, ValueError:
            raise _OllamaRequestRejected("contextual text artifact is not valid UTF-8") from None
        prompt_parts.append(
            "\n".join(
                (
                    _TEXT_ARTIFACT_FRAME_BEGIN,
                    f"display_name: {json.dumps(block['display_name'], ensure_ascii=False)}",
                    f"media_type: {json.dumps(media_type, ensure_ascii=False)}",
                    f"content_utf8_bytes: {len(raw_content)}",
                    "content:",
                    content,
                    _TEXT_ARTIFACT_FRAME_END,
                )
            )
        )
    prompt = "\n\n".join(prompt_parts)
    if (
        has_text_artifact
        and len(prompt.encode("utf-8")) > _OLLAMA_CONTEXTUAL_TEXT_PROMPT_MAX_UTF8_BYTES
    ):
        raise _OllamaRequestRejected("contextual text prompt exceeds provider limit")
    return _OllamaModelInput(prompt=prompt, images=tuple(images))


def _ollama_max_output_tokens(
    model_request: ModelInferenceRequest | ContextualModelInferenceRequest,
) -> int | None:
    if type(model_request) not in (ModelInferenceRequest, ContextualModelInferenceRequest):
        raise OllamaProviderRuntimeError("invalid model inference request")
    generation = model_request.payload.get("generation")
    if not isinstance(generation, Mapping) or "max_output_tokens" not in generation:
        return None
    value = generation["max_output_tokens"]
    if type(value) is not int or not 1 <= value <= _OLLAMA_MAX_OUTPUT_TOKENS:
        raise _OllamaRequestRejected("max output token count exceeds provider limit")
    return value


def _ollama_embedding_request_payload(
    model_request: ModelEmbeddingRequest,
    *,
    context_length: int,
) -> dict[str, object]:
    if type(model_request) is not ModelEmbeddingRequest:
        raise OllamaProviderRuntimeError("invalid model embedding request")
    return {
        "model": model_request.requested_model_id,
        "input": list(model_request.text_inputs),
        "truncate": False,
        "options": {"num_ctx": context_length},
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
    preprocessing_limit(payload["query_preprocessing_id"])
    revision_id = payload["revision_id"]
    if (
        payload["provider_id"] != OLLAMA_EMBEDDING_PROVIDER_ID
        or payload["provider_plugin_id"] != OLLAMA_PLUGIN_ID
        or payload["model_id"] != model_id
        or payload["revision_kind"] != "immutable"
        or type(revision_id) is not str
        or not revision_id.startswith("sha256:")
        or not _is_ollama_model_digest(revision_id.removeprefix("sha256:"))
        or payload["query_preprocessing_id"] != payload["document_preprocessing_id"]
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
    if isinstance(value, float) and not math.isfinite(value):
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
    request_schema_id: str = MODEL_INFER_REQUEST_SCHEMA_ID,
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
            "request_schema": request_schema_id,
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
    return {"stop": "complete", "length": "max_output_tokens"}.get(done_reason, "provider_stopped")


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
    try:
        recipe = preprocessing_id(context_length(show_response))
    except ValueError:
        raise OllamaProviderRuntimeError("embedding context metadata is unavailable") from None
    return {
        "revision_kind": "immutable",
        "revision_id": f"sha256:{_require_ollama_model_digest(digest)}",
        "dimensions": dimensions,
        "query_preprocessing_id": recipe,
        "document_preprocessing_id": recipe,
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


def apply_thinking_preference(native, context, settings, details):
    from branespace.plugin_api.model_context import requested_reasoning_effort

    effort = requested_reasoning_effort(context, settings)
    controls = details.get("thinking")
    if not effort or not isinstance(controls, Mapping):
        return
    values = controls.get("values")
    if not isinstance(values, (list, tuple)):
        return
    if effort in values:
        native["think"] = effort
    elif (
        effort == "none"
        and any(value is False for value in values)
        and any(value is True or type(value) is str for value in values)
    ):
        native["think"] = False


def retained_model_details(response, capabilities):
    details = {"capabilities": sorted(capabilities)}
    info = response.get("model_info")
    if type(info) is not dict:
        return details
    architecture = info.get("general.architecture")
    if type(architecture) is not str or len(architecture) > 255:
        return details
    details["model_info"] = {
        key: value if type(value := info.get(key)) is int and 0 < value < 2**31 else None
        for key in (f"{architecture}.embedding_length", f"{architecture}.context_length")
    }
    details["model_info"]["general.architecture"] = architecture
    return details


def inference_context_facts(settings, details, running, model_id, digest):
    from branespace.plugin_api.model_context import model_context_facts_payload

    allocated = settings.get("num_ctx")
    if allocated is not None and (type(allocated) is not int or allocated <= 0):
        raise OllamaProviderRuntimeError("invalid runtime context allocation")
    if allocated is None and type(running) is dict and type(running.get("models")) is list:
        matches = [
            row
            for row in running["models"]
            if type(row) is dict and row.get("name") == model_id and row.get("digest") == digest
        ]
        if len(matches) == 1:
            value = matches[0].get("context_length")
            if type(value) is int and value > 0:
                allocated = value
    # Architecture bounds the fallback, but does not establish allocation.
    info = details.get("model_info", {})
    architectural = info.get(str(info.get("general.architecture")) + ".context_length")
    return model_context_facts_payload(
        model_revision=digest,
        context_window_tokens=architectural,
        runtime_context_tokens=allocated,
        requires_runtime_allocation=True,
    )


def prepare_model_request(request, context):
    """Ollama has no tokenize endpoint: estimate text bytes and image token reserves.

    Complete text, the model template and explicit image estimates participate.
    This is never an exact tokenizer result or a capacity guarantee.
    """
    from branespace.plugin_api.model_context import (
        TokenCountKind,
        parse_model_context_facts,
        prepared_native_model_request,
    )
    from ollama_provider.function_tools import chat_payload, is_tool_request, parse_request
    from ollama_provider.image_accounting import estimate_input_tokens, without_images
    from ollama_provider.runtime import (
        OLLAMA_CONNECTION_TYPE_ID,
        _get_ollama_json,
        _require_current_ollama_local_model,
    )
    from ollama_provider.structured_outputs import generate_payload
    from ollama_provider.structured_outputs import parse_request as parse_structured

    connection = context.require_default_connection(OLLAMA_CONNECTION_TYPE_ID)
    settings = dict(connection.settings)
    requested = getattr(context, "requested_model_context_tokens", None)
    if settings.get("num_ctx") is None and type(requested) is int and requested > 0:
        settings["num_ctx"] = requested
    base_url = _ollama_base_url(settings)
    if isinstance(request.payload, Mapping) and "result_schema" in request.payload:
        native = generate_payload(parse_structured(request.payload), settings=settings)
        capability = "completion"
    else:
        tool_request, base = (
            parse_request(request.payload)
            if is_tool_request(request.payload)
            else (None, request.payload)
        )
        parsed = _model_inference_request(base)
        native = _ollama_request_payload(
            parsed, settings=settings, model_input=_ollama_model_input(parsed)
        )
        if tool_request is not None:
            native = chat_payload(tool_request, native)
        capability = "tools" if tool_request is not None else "completion"
    digest, details = _require_current_ollama_local_model(
        base_url=base_url,
        model_id=native["model"],
        required_capability=capability,
    )
    apply_thinking_preference(native, context, settings, details)
    running = _get_ollama_json(url=base_url + "/ps", timeout=10)
    facts = parse_model_context_facts(
        inference_context_facts(
            settings,
            details,
            running,
            native["model"],
            digest,
        )
    )
    if facts.runtime_context_tokens is not None:
        # Pin an observed allocation in the exact request, so unloading or a
        # different process's later allocation cannot silently shrink this call.
        native.setdefault("options", {})["num_ctx"] = facts.runtime_context_tokens
    template = details.get("template", "")
    if type(template) is not str:
        raise OllamaProviderRuntimeError("invalid model template")
    if (
        getattr(context, "model_response_streaming", False) is True
        and "tool_definitions" not in request.payload
        and "result_schema" not in request.payload
    ):
        native["stream"] = True
    alternative = without_images(native)
    if alternative is not None and "vision" not in _ollama_model_capabilities(details):
        native, alternative = alternative, None
    return prepared_native_model_request(
        core_request=request.payload,
        native_request=native,
        image_fallback=alternative,
        facts=facts,
        input_tokens=estimate_input_tokens(native, settings) + len(template.encode("utf-8")),
        kind=TokenCountKind.ESTIMATED,
        method="ollama.native-text-template.configured-image-tokens.v1",
    )
