"""Responses-native counting; unknown model capacities stay explicitly unknown."""

import json
from collections.abc import Mapping
from time import monotonic

from branespace.plugin_api.model_context import (
    ModelContextFacts,
    TokenCountKind,
    prepared_native_model_request,
    requested_reasoning_effort,
)

CONTEXT_FACTS = ModelContextFacts("openai.models.capacity-unreported")
ACCOUNTING_METHOD = "openai.responses.input_tokens"
COUNT_URL = "https://api.openai.com/v1/responses/input_tokens"
_COUNT_FIELDS = frozenset(
    (
        "conversation",
        "input",
        "instructions",
        "model",
        "parallel_tool_calls",
        "personality",
        "previous_response_id",
        "reasoning",
        "text",
        "tool_choice",
        "tools",
        "truncation",
    )
)


def native_request(payload, *, effort=None):
    from openai_function_tools import is_tool_request, parse_request, responses_payload

    from . import _model_inference_request, _openai_request_payload
    from .model_evidence import reasoning_options

    if isinstance(payload, Mapping) and "result_schema" in payload:
        from openai_structured_outputs import parse_request, responses_payload

        native = responses_payload(parse_request(payload))
    elif is_tool_request(payload):
        parsed, base = parse_request(payload)
        body = _openai_request_payload(_model_inference_request(base))
        body.update(reasoning_options(body["model"], effort))
        native = responses_payload(parsed, body)
        native["truncation"] = "disabled"
        return native
    else:
        native = _openai_request_payload(_model_inference_request(payload))
    native.update(reasoning_options(native["model"], effort))
    native["truncation"] = "disabled"
    return native


def without_images(native):
    inputs = native.get("input")
    if not isinstance(inputs, list):
        return None
    reduced = []
    changed = False
    for item in inputs:
        content = item.get("content")
        if (
            item.get("role") == "user"
            and isinstance(content, list)
            and any(p["type"] == "input_image" for p in content)
        ):
            if not any(p["type"] == "input_text" and p["text"].strip() for p in content):
                return None
            parts = [p for p in content if p["type"] != "input_image"]
            parts.append(
                {"type": "input_text", "text": "[Image input unavailable for this model.]"}
            )
            reduced.append({**item, "content": parts})
            changed = True
        else:
            reduced.append(item)
    return {**native, "input": reduced} if changed else None


def count_input(native, connection, timeout):
    from branespace_openai_http_transport import _HTTP_TRANSPORT_MAX_INPUT_BYTES

    from . import _openai_organization_id, _post_openai_json

    count_payload = {key: value for key, value in native.items() if key in _COUNT_FIELDS}
    body_budget = _HTTP_TRANSPORT_MAX_INPUT_BYTES * 3 // 4 - 64 * 1024
    if len(json.dumps(count_payload, separators=(",", ":")).encode()) > body_budget:
        return None
    counted = _post_openai_json(
        url=COUNT_URL,
        payload=count_payload,
        api_key=connection.require_secret("api_key").reveal(),
        organization_id=_openai_organization_id(connection.settings),
        timeout=timeout,
    )
    value = counted.get("input_tokens")
    if type(value) is not int or value < 0:
        raise ValueError("invalid native input token count")
    return value


def send_inference(request, context, native, connection, send):
    from branespace.plugin_api.model_context import send_with_image_fallback

    from branespace_openai_http_transport import (
        OpenAIHttpTransportError,
        OpenAIImageInputUnsupported,
    )

    from . import OPENAI_CONNECTION_TYPE_ID, OPENAI_INFERENCE_TIMEOUT_SECONDS
    from .model_evidence import supports_image_input

    current = connection

    def revalidate(_remaining):
        nonlocal current
        candidate = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
        if candidate is not connection and (
            candidate.connection_id != connection.connection_id
            or candidate.settings != connection.settings
        ):
            raise OpenAIHttpTransportError("access_denied")
        current = candidate

    alternative = without_images(native)
    return send_with_image_fallback(
        context,
        request.payload,
        native,
        alternative=alternative,
        image_supported=supports_image_input(native["model"]) if alternative is not None else None,
        rejection=OpenAIImageInputUnsupported,
        send=lambda body, left: send(body, left, current),
        revalidate=revalidate,
        measure=lambda body, left: count_input(body, current, min(30, left)),
        timeout=OPENAI_INFERENCE_TIMEOUT_SECONDS,
    )


def prepare_model_request(request, context):
    from branespace_openai_http_transport import OpenAIImageInputUnsupported

    from . import OPENAI_CONNECTION_TYPE_ID
    from .model_evidence import supports_image_input

    connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
    native = native_request(
        request.payload, effort=requested_reasoning_effort(context, connection.settings)
    )
    if (
        getattr(context, "model_response_streaming", False) is True
        and "tool_definitions" not in request.payload
        and "result_schema" not in request.payload
    ):
        native["stream"] = True
    alternative = without_images(native)
    if alternative is not None and supports_image_input(native["model"]) is False:
        native, alternative = alternative, None
    deadline = monotonic() + 30
    try:
        tokens = count_input(native, connection, 30)
    except OpenAIImageInputUnsupported:
        if alternative is None or (remaining := deadline - monotonic()) <= 0:
            raise
        native, alternative = alternative, None
        tokens = count_input(native, connection, remaining)
    return prepared_native_model_request(
        core_request=request.payload,
        native_request=native,
        image_fallback=alternative,
        facts=CONTEXT_FACTS,
        input_tokens=tokens,
        kind=TokenCountKind.MEASURED if tokens is not None else TokenCountKind.UNSUPPORTED,
        method=ACCOUNTING_METHOD,
    )
