from __future__ import annotations

import base64
import json
import math
import struct
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence

from branespace.plugin_api.contracts.models.embed_v1 import (
    ModelEmbeddingContractValidationError,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
    ModelEmbeddingVectorSpace,
    validate_model_embed_response_for_vector_space,
)
from branespace.plugin_api.contracts.models.infer_contextual_v1 import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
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
from branespace.plugin_api.model_context import model_native_payload, requested_reasoning_effort
from branespace.plugin_api.runtime.provider_failure_v1 import (
    CapabilityProviderFailure,
    CapabilityProviderFailureCode,
)

from branespace_openai_http_transport import (
    HTTP_DEFAULT_MAX_RESPONSE_BYTES as OPENAI_DEFAULT_MAX_RESPONSE_BYTES,
)
from branespace_openai_http_transport import (
    HTTP_UNIFIED_MAX_INPUT_BYTES as OPENAI_UNIFIED_MAX_INPUT_BYTES,
)
from branespace_openai_http_transport import (
    OpenAIHttpTransportError,
)
from branespace_openai_http_transport import (
    run_openai_http_transport_process as _run_openai_http_transport_process,
)
from openai_responses_tools import (
    OpenAINativeToolTranslationError,
    image_generation_request_payload,
    image_generation_response_payload,
    parse_image_generation_request,
    report_web_search_failure,
)
from openai_token_usage import report_token_usage

from .discovery import (
    _MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
    _OPENAI_EMBEDDING_DIMENSIONS,
    AGENT_TOOL_PROVIDER_OPTIONS_QUERY_SCHEMA_ID,
    AGENT_TOOL_PROVIDER_OPTIONS_SCHEMA_ID,
    MODEL_PROVIDER_ACCOUNT_CATALOG_QUERY_SCHEMA_ID,
    MODEL_PROVIDER_ACCOUNT_CATALOG_SCHEMA_ID,
    MODEL_PROVIDER_OPTIONS_SCHEMA_ID,
    OPENAI_CATALOG_MAX_RESPONSE_BYTES,
    OPENAI_CATALOG_TIMEOUT_SECONDS,
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_DATA_EGRESS_CLASS,
    OPENAI_EMBEDDING_MODELS,
    OPENAI_EMBEDDING_PREPROCESSING_ID,
    OPENAI_EMBEDDING_PROVIDER_ID,
    OPENAI_EMBEDDING_TIMEOUT_SECONDS,
    OPENAI_EMBEDDINGS_URL,
    OPENAI_INFERENCE_TIMEOUT_SECONDS,
    OPENAI_MODELS_URL,
    OPENAI_NATIVE_TOOL_TIMEOUT_SECONDS,
    OPENAI_PLUGIN_ID,
    OPENAI_PROVIDER_CLASS,
    OPENAI_PROVIDER_ID,
    OPENAI_RESPONSES_URL,
    OpenAIProviderRuntimeError,
    _openai_account_catalog_envelope,
    _openai_account_catalog_query,
    _openai_agent_tool_options_envelope,
    _openai_agent_tool_options_query,
    _openai_model_options_envelope,
    _openai_model_options_query,
    _openai_responses_model_id_supported,
    resolve_openai_account_catalog,
    resolve_openai_embedding_options,
    resolve_openai_embedding_target,
    resolve_openai_image_generation_options,
    resolve_openai_inference_options,
    resolve_openai_web_search_options,
)
from .model_evidence import reasoning_options
from .streaming import (
    _ACTIVITY_TEXT_DELTA_BYTES as _ACTIVITY_TEXT_DELTA_BYTES,
)
from .streaming import (
    _OPENAI_MAX_STREAM_EVENT_BYTES,
    _OpenAIResponsesStreamParser,
)
from .streaming import (
    _emit_output_text_delta as _emit_output_text_delta,
)

_OPENAI_IMAGE_MAX_STREAM_EVENT_BYTES = 16 * 1024 * 1024
_OPENAI_IMAGE_MAX_STREAM_TOTAL_BYTES = 32 * 1024 * 1024
_OPENAI_NATIVE_IMAGE_MEDIA_TYPES = frozenset(("image/gif", "image/jpeg", "image/png", "image/webp"))
_OPENAI_SVG_MEDIA_TYPE = "image/svg+xml"


def handle_model_infer(request, context):
    try:
        # Imported only by inference. Embedding's artifact identity is independent
        # of native and function-tool translation modules.
        from openai_function_tools import is_tool_request

        if isinstance(request.payload, Mapping) and "result_schema" in request.payload:
            return _handle_model_infer_structured(request, context)

        if is_tool_request(request.payload):
            return _handle_model_infer_tools(request, context)
        return _handle_model_infer(request, context)
    except OpenAIHttpTransportError as exc:
        return _provider_failure(exc.failure_code)
    except TimeoutError:
        return _provider_failure(CapabilityProviderFailureCode.TIMEOUT)
    except OpenAIProviderRuntimeError:
        return _provider_failure(CapabilityProviderFailureCode.PROVIDER_FAILED)


def _handle_model_infer(request, context):
    model_request = _model_inference_request(request.payload)
    connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
    body = _openai_request_payload(model_request)
    body.update(
        reasoning_options(body["model"], requested_reasoning_effort(context, connection.settings))
    )
    provider_payload = model_native_payload(context, request.payload, body)
    from .context import send_inference

    streaming = (
        provider_payload.get("stream") is True
        if getattr(context, "model_request_prepared", False) is True
        else getattr(context, "activity_available", False) is True
    )
    if streaming:
        provider_payload["stream"] = True

    def send(native, timeout, current):
        options = dict(
            url=OPENAI_RESPONSES_URL,
            payload=native,
            api_key=current.require_secret("api_key").reveal(),
            organization_id=_openai_organization_id(current.settings),
            timeout=timeout,
        )
        if streaming:
            return _post_openai_streaming_response(**options, context=context)
        return _post_openai_json(**options)

    provider_response = send_inference(request, context, provider_payload, connection, send)
    report_token_usage(context, provider_response)
    return _model_response_from_openai_response(
        provider_response,
        request_schema_id=(
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
            if isinstance(model_request, ContextualModelInferenceRequest)
            else MODEL_INFER_REQUEST_SCHEMA_ID
        ),
    )


def _handle_model_infer_structured(request, context):
    from openai_structured_outputs import (
        StructuredTranslationError,
        decode_response,
        parse_request,
        responses_payload,
    )

    try:
        model_request = parse_request(request.payload)
        body = responses_payload(model_request)
    except StructuredTranslationError:
        return _provider_failure(CapabilityProviderFailureCode.REQUEST_REJECTED)
    connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
    body.update(
        reasoning_options(body["model"], requested_reasoning_effort(context, connection.settings))
    )
    provider_payload = model_native_payload(context, request.payload, body)
    organization_id = _openai_organization_id(connection.settings)
    api_key = connection.require_secret("api_key").reveal()
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    if organization_id is not None:
        headers["OpenAI-Organization"] = organization_id
    _require_openai_endpoint_url(OPENAI_RESPONSES_URL)
    http_request = urllib.request.Request(
        OPENAI_RESPONSES_URL,
        data=json.dumps(provider_payload, separators=(",", ":")).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    raw = _run_openai_http_transport_process(http_request, timeout=OPENAI_INFERENCE_TIMEOUT_SECONDS)
    report_token_usage(context, raw)
    try:
        return decode_response(raw, request=model_request).payload
    except StructuredTranslationError:
        return _provider_failure(CapabilityProviderFailureCode.PROVIDER_FAILED)


def _handle_model_infer_tools(request, context):
    from branespace.plugin_api.contracts.model_infer_tools_v1 import (
        AgentToolContractValidationError,
    )

    from openai_function_tools import (
        decode_response,
        parse_request,
        responses_payload,
        validated_tool_schemas,
    )

    try:
        tools_request, base_payload = parse_request(request.payload)
        validated = validated_tool_schemas(tools_request)
        model_request = _model_inference_request(base_payload)
        body = _openai_request_payload(model_request)
    except AgentToolContractValidationError:
        return _provider_failure(CapabilityProviderFailureCode.REQUEST_REJECTED)
    connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
    body.update(
        reasoning_options(body["model"], requested_reasoning_effort(context, connection.settings))
    )
    native = responses_payload(tools_request, body, validated=validated)
    provider_payload = model_native_payload(context, request.payload, native)
    _require_openai_endpoint_url(OPENAI_RESPONSES_URL)
    from .context import send_inference

    def send(native, timeout, current):
        api_key = current.require_secret("api_key").reveal()
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
        organization_id = _openai_organization_id(current.settings)
        if organization_id is not None:
            headers["OpenAI-Organization"] = organization_id
        http_request = urllib.request.Request(
            OPENAI_RESPONSES_URL,
            data=json.dumps(native, separators=(",", ":")).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        transport_options = (
            {"max_input_bytes": OPENAI_UNIFIED_MAX_INPUT_BYTES}
            if tools_request["schema_version"] == 4
            else {}
        )
        return _run_openai_http_transport_process(
            http_request, timeout=timeout, **transport_options
        )

    raw = send_inference(request, context, provider_payload, connection, send)
    report_token_usage(context, raw)
    return decode_response(
        raw,
        expected_model_id=provider_payload["model"],
        request_schema_version=tools_request["schema_version"],
        accepts_reasoning=provider_payload.get("reasoning") != {"effort": "none"},
        tool_definitions=tools_request["tool_definitions"],
    ).payload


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
        timeout=OPENAI_EMBEDDING_TIMEOUT_SECONDS,
    )
    report_token_usage(context, provider_response, embedding=True)
    return _model_embedding_response_from_openai_response(
        provider_response,
        model_request=model_request,
        vector_space=vector_space,
    )


def handle_image_generate(request, context):
    try:
        return _handle_image_generate(request, context)
    except OpenAIHttpTransportError as exc:
        return _provider_failure(exc.failure_code)
    except OpenAINativeToolTranslationError, OpenAIProviderRuntimeError:
        return _provider_failure(CapabilityProviderFailureCode.PROVIDER_FAILED)


def _handle_image_generate(request, context):
    image_request = parse_image_generation_request(request.payload)
    connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
    organization_id = _openai_organization_id(connection.settings)
    api_key = connection.require_secret("api_key").reveal()
    provider_payload = image_generation_request_payload(image_request)
    provider_payload["stream"] = True
    provider_response = _post_openai_streaming_response(
        url=OPENAI_RESPONSES_URL,
        payload=provider_payload,
        api_key=api_key,
        organization_id=organization_id,
        timeout=OPENAI_NATIVE_TOOL_TIMEOUT_SECONDS,
        context=context,
        max_event_bytes=_OPENAI_IMAGE_MAX_STREAM_EVENT_BYTES,
        max_response_bytes=_OPENAI_IMAGE_MAX_STREAM_TOTAL_BYTES,
        emit_text_deltas=False,
    )
    return image_generation_response_payload(provider_response, request=image_request)


def handle_web_search(request, context):
    try:
        from .web_search import execute_web_search

        return execute_web_search(
            request,
            context,
            post_response=_post_openai_streaming_response,
            organization_id_from_settings=_openai_organization_id,
        )
    except OpenAIHttpTransportError as exc:
        report_web_search_failure(request, exc)
        return _provider_failure(exc.failure_code)
    except (OpenAINativeToolTranslationError, OpenAIProviderRuntimeError) as exc:
        report_web_search_failure(request, exc)
        return _provider_failure(CapabilityProviderFailureCode.PROVIDER_FAILED)


def _provider_failure(code: object) -> CapabilityProviderFailure:
    if type(code) is not CapabilityProviderFailureCode:
        try:
            code = CapabilityProviderFailureCode(code)
        except TypeError, ValueError:
            code = CapabilityProviderFailureCode.PROVIDER_FAILED
    return CapabilityProviderFailure(code)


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
            elif block["media_type"] in _OPENAI_NATIVE_IMAGE_MEDIA_TYPES:
                content.append(
                    {
                        "type": "input_image",
                        "image_url": (f"data:{block['media_type']};base64,{block['data']}"),
                    }
                )
            elif block["media_type"] == _OPENAI_SVG_MEDIA_TYPE:
                try:
                    svg_bytes = base64.b64decode(block["data"], validate=True)
                except ValueError:
                    raise OpenAIProviderRuntimeError(
                        "contextual SVG artifact is not valid UTF-8"
                    ) from None
                try:
                    svg_source = svg_bytes.decode("utf-8")
                except UnicodeDecodeError:
                    raise OpenAIProviderRuntimeError(
                        "contextual SVG artifact is not valid UTF-8"
                    ) from None
                content.append(
                    {
                        "type": "input_text",
                        "text": (
                            f"Attached artifact {block['display_name']} "
                            f"({block['media_type']}). Its complete UTF-8 SVG source follows:\n\n"
                            f"{svg_source}"
                        ),
                    }
                )
            elif block["media_type"].startswith("image/"):
                raise OpenAIProviderRuntimeError("contextual image media type is unsupported")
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
    payload: dict[str, object] = {
        "model": model_id,
        "input": provider_input,
        "store": False,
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
    max_event_bytes: int = _OPENAI_MAX_STREAM_EVENT_BYTES,
    max_response_bytes: int | None = None,
    emit_text_deltas: bool = True,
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
    parser = _OpenAIResponsesStreamParser(
        context,
        max_event_bytes=max_event_bytes,
        emit_text_deltas=emit_text_deltas,
    )
    transport_kwargs = {"timeout": timeout, "on_chunk": parser.feed}
    if max_response_bytes is not None:
        transport_kwargs["max_response_bytes"] = max_response_bytes
    _run_openai_http_transport_process(request, **transport_kwargs)
    return parser.finish()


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
        value
        not in (
            OPENAI_RESPONSES_URL,
            OPENAI_EMBEDDINGS_URL,
            OPENAI_MODELS_URL,
            "https://api.openai.com/v1/responses/input_tokens",
        )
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
        max_bytes = OPENAI_DEFAULT_MAX_RESPONSE_BYTES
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


def __getattr__(name):
    if name == "OPENAI_INFERENCE_MODELS":
        from .model_evidence import text_responses_model_ids

        return text_responses_model_ids()
    raise AttributeError(name)


def register(context) -> None:
    from .registration import register as register_provider

    register_provider(context)


__all__ = (
    "_MODEL_PROVIDER_OPTIONS_MAX_OPTIONS",
    "_OPENAI_EMBEDDING_DIMENSIONS",
    "AGENT_TOOL_PROVIDER_OPTIONS_QUERY_SCHEMA_ID",
    "AGENT_TOOL_PROVIDER_OPTIONS_SCHEMA_ID",
    "MODEL_PROVIDER_ACCOUNT_CATALOG_QUERY_SCHEMA_ID",
    "MODEL_PROVIDER_ACCOUNT_CATALOG_SCHEMA_ID",
    "MODEL_PROVIDER_OPTIONS_SCHEMA_ID",
    "OPENAI_CATALOG_MAX_RESPONSE_BYTES",
    "OPENAI_CATALOG_TIMEOUT_SECONDS",
    "OPENAI_CONNECTION_TYPE_ID",
    "OPENAI_DATA_EGRESS_CLASS",
    "OPENAI_EMBEDDING_MODELS",
    "OPENAI_EMBEDDING_PREPROCESSING_ID",
    "OPENAI_EMBEDDING_PROVIDER_ID",
    "OPENAI_EMBEDDING_TIMEOUT_SECONDS",
    "OPENAI_EMBEDDINGS_URL",
    "OPENAI_INFERENCE_MODELS",
    "OPENAI_INFERENCE_TIMEOUT_SECONDS",
    "OPENAI_MODELS_URL",
    "OPENAI_NATIVE_TOOL_TIMEOUT_SECONDS",
    "OPENAI_PLUGIN_ID",
    "OPENAI_PROVIDER_CLASS",
    "OPENAI_PROVIDER_ID",
    "OPENAI_RESPONSES_URL",
    "OpenAIProviderRuntimeError",
    "_openai_account_catalog_envelope",
    "_openai_account_catalog_query",
    "_openai_agent_tool_options_envelope",
    "_openai_agent_tool_options_query",
    "_openai_model_options_envelope",
    "_openai_model_options_query",
    "_openai_responses_model_id_supported",
    "resolve_openai_account_catalog",
    "resolve_openai_embedding_options",
    "resolve_openai_embedding_target",
    "resolve_openai_image_generation_options",
    "resolve_openai_inference_options",
    "resolve_openai_web_search_options",
)
