from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Mapping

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
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
OPENAI_PROVIDER_CLASS = "cloud_api"
OPENAI_DATA_EGRESS_CLASS = "external_provider"
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
OPENAI_TIMEOUT_SECONDS = 30
OPENAI_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.models"
MODEL_INFER_CONTRACT_ID = "model.infer.v1"
MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)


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
