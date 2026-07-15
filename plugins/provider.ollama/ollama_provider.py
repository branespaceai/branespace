from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any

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
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_PROVIDER_CLASS = "local_runtime"
OLLAMA_DATA_EGRESS_CLASS = "local_process"
OLLAMA_DEFAULT_BASE_URL = "http://localhost:11434/api"
OLLAMA_GENERATE_TIMEOUT_SECONDS = 30
OLLAMA_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.models"
MODEL_INFER_CONTRACT_ID = "model.infer.v1"
MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)
_LOOPBACK_HOSTS = frozenset(("localhost", "127.0.0.1", "::1"))


class OllamaProviderRuntimeError(RuntimeError):
    """Raised for sanitized Ollama provider runtime failures."""


class _RejectOllamaRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        file_pointer.close()
        raise OllamaProviderRuntimeError("provider HTTP failure")


def handle_model_infer(request, context):
    connection = context.require_default_connection(OLLAMA_CONNECTION_TYPE_ID)
    base_url = _ollama_base_url(connection.settings)
    model_request = ModelInferenceRequest.from_payload(request.payload)
    provider_payload = _ollama_request_payload(model_request, settings=connection.settings)
    provider_response = _post_ollama_json(
        url=f"{base_url}/generate",
        payload=provider_payload,
        timeout=OLLAMA_GENERATE_TIMEOUT_SECONDS,
    )
    return _model_response_from_ollama_response(provider_response)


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
    timeout: int,
) -> Mapping[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(dict(payload), separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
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


def _model_response_from_ollama_response(response: Mapping[str, object]) -> Mapping[str, object]:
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
