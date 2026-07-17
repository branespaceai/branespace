from __future__ import annotations

import base64
import http.client
import json
import math
import struct
import urllib.error
import urllib.request
from collections.abc import Mapping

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

OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.openai.embedding"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
OPENAI_PROVIDER_CLASS = "cloud_api"
OPENAI_DATA_EGRESS_CLASS = "external_provider"
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
OPENAI_EMBEDDINGS_URL = "https://api.openai.com/v1/embeddings"
OPENAI_TIMEOUT_SECONDS = 30
OPENAI_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
OPENAI_EMBEDDING_PREPROCESSING_ID = "openai.embedding.raw_text.v1"
OPENAI_EMBEDDING_MODELS = (
    ("text-embedding-3-small", 1_536),
    ("text-embedding-3-large", 3_072),
)
OPENAI_INFERENCE_MODELS = ("gpt-5.5",)
MODEL_PROVIDER_OPTIONS_SCHEMA_ID = "model.provider_options.v1"
MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.models"
MODEL_INFER_CONTRACT_ID = "model.infer.v1"
MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)
_OPENAI_EMBEDDING_DIMENSIONS = dict(OPENAI_EMBEDDING_MODELS)
_MODEL_PROVIDER_OPTIONS_MAX_OPTIONS = 256


class OpenAIProviderRuntimeError(RuntimeError):
    """Raised for sanitized OpenAI provider runtime failures."""


class _RejectOpenAIRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        file_pointer.close()
        raise OpenAIProviderRuntimeError("provider HTTP failure")


def handle_model_infer(request, context):
    model_request = ModelInferenceRequest.from_payload(request.payload)
    connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
    organization_id = _openai_organization_id(connection.settings)
    api_key = connection.require_secret("api_key").reveal()
    provider_payload = _openai_request_payload(model_request)
    provider_response = _post_openai_json(
        url=OPENAI_RESPONSES_URL,
        payload=provider_payload,
        api_key=api_key,
        organization_id=organization_id,
        timeout=OPENAI_TIMEOUT_SECONDS,
    )
    return _model_response_from_openai_response(provider_response)


def handle_model_embed(request, context):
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


def resolve_openai_inference_options(query, context):
    del context
    return _openai_model_options_envelope(
        query=query,
        provider_id=OPENAI_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        supported_models=OPENAI_INFERENCE_MODELS,
        embedding_dimensions=None,
    )


def resolve_openai_embedding_options(query, context):
    del context
    return _openai_model_options_envelope(
        query=query,
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        supported_models=tuple(model_id for model_id, _dimensions in OPENAI_EMBEDDING_MODELS),
        embedding_dimensions=_OPENAI_EMBEDDING_DIMENSIONS,
    )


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
) -> dict[str, object]:
    requested_model_id, max_options = _openai_model_options_query(query)
    selected_models = (
        supported_models[:max_options] if requested_model_id is None else (requested_model_id,)
    )

    options: list[dict[str, object]] = []
    for model_id in selected_models:
        available = model_id in supported_models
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


def _openai_request_payload(model_request: ModelInferenceRequest) -> dict[str, object]:
    model_id = selected_model_id(model_request.payload)
    if model_id is None:
        raise OpenAIProviderRuntimeError("selected model id is unavailable")
    payload: dict[str, object] = {
        "model": model_id,
        "input": "\n\n".join(model_request.text_inputs),
    }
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
    try:
        opener = urllib.request.build_opener(_RejectOpenAIRedirects())
        with opener.open(request, timeout=timeout) as response:
            raw_body = _read_openai_response_body(response)
    except TimeoutError as exc:
        raise OpenAIProviderRuntimeError("provider timeout") from exc
    except urllib.error.HTTPError as exc:
        try:
            exc.close()
        finally:
            raise OpenAIProviderRuntimeError("provider HTTP failure") from exc
    except urllib.error.URLError as exc:
        raise OpenAIProviderRuntimeError("provider network failure") from exc
    except http.client.HTTPException as exc:
        raise OpenAIProviderRuntimeError("provider network failure") from exc
    except OSError as exc:
        raise OpenAIProviderRuntimeError("provider network failure") from exc

    try:
        decoded = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OpenAIProviderRuntimeError("provider returned invalid JSON") from exc
    if not isinstance(decoded, Mapping):
        raise OpenAIProviderRuntimeError("provider response was not an object")
    return decoded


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


def _model_response_from_openai_response(response: Mapping[str, object]) -> Mapping[str, object]:
    stop_reason = _openai_stop_reason(response)
    text = _aggregate_output_text(response)
    payload = {
        "schema_version": 1,
        "output": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "usage": {},
        "provider_trace": {
            "provider_id": OPENAI_PROVIDER_ID,
            "provider_plugin_id": OPENAI_PLUGIN_ID,
            "request_schema": MODEL_INFER_REQUEST_SCHEMA_ID,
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


def _aggregate_output_text(response: Mapping[str, object]) -> str:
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
