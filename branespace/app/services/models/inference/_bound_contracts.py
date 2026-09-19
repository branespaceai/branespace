from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import provider_failure_code_or_default
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_REQUEST_SCHEMA_VERSION,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
    MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
    MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID,
    ModelInferenceRequest,
    ModelInferenceResponse,
    ModelInferenceStructuredRequest,
    ModelInferenceStructuredResponse,
    selected_model_id,
    validate_model_infer_structured_result,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_VERSION,
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_PROVIDER_ERROR_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
    MODEL_RESPONSE_CONTRACT_INVALID_REASON,
    MODEL_RESPONSE_ERROR_TYPE,
    MODEL_RESPONSE_VALID_REASON,
    MODEL_RESULT_MAX_OUTPUT_TOKENS_REASON,
    MODEL_RESULT_PROVIDER_STOPPED_REASON,
    MODEL_RESULT_REFUSED_REASON,
)

if TYPE_CHECKING:
    from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult

    from .bound_invocations import _PresealedModelInferenceChild

__all__: tuple[str, ...] = ()

_BOUND_CONTRACTS = {
    (MODEL_INFER_CONTRACT_ID, MODEL_INFER_CONTRACT_DIGEST): MODEL_INFER_REQUEST_SCHEMA_ID,
    (
        MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    ): MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    (
        MODEL_INFER_STRUCTURED_CONTRACT_ID,
        MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    ): MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
}
_NONCOMPLETE_REASONS = {
    "max_output_tokens": MODEL_RESULT_MAX_OUTPUT_TOKENS_REASON,
    "provider_stopped": MODEL_RESULT_PROVIDER_STOPPED_REASON,
    "refused": MODEL_RESULT_REFUSED_REASON,
}


def _host_authored_request(
    *,
    child: _PresealedModelInferenceChild,
    text_inputs: tuple[str, ...],
    artifact_inputs: tuple[object, ...] = (),
    max_output_tokens: int | None,
    structured_result: tuple[str, int] | None = None,
) -> ModelInferenceRequest | ContextualModelInferenceRequest | ModelInferenceStructuredRequest:
    if type(text_inputs) is not tuple or any(type(text) is not str for text in text_inputs):
        raise ValueError
    if max_output_tokens is not None and (
        type(max_output_tokens) is not int or max_output_tokens <= 0
    ):
        raise ValueError
    generation = {} if max_output_tokens is None else {"max_output_tokens": max_output_tokens}
    model_id = child.authority_scope.payload["model"]["model_id"]
    if type(artifact_inputs) is not tuple:
        raise ValueError
    contextual = _is_contextual_child(child)
    structured = _request_schema_id(child) == MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID
    if structured != (structured_result is not None):
        raise ValueError
    if contextual != bool(artifact_inputs):
        raise ValueError
    payload = {
        "schema_version": (
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_VERSION
            if contextual
            else MODEL_INFER_REQUEST_SCHEMA_VERSION
        ),
        "input": [
            *({"type": "text", "text": text} for text in text_inputs),
            *artifact_inputs,
        ],
        "generation": generation,
        "model": {"requested_model_id": model_id},
        "metadata": {},
    }
    if structured_result is not None:
        payload["result_schema"] = {
            "schema_language": "model.result_schema.v1",
            "schema_canonical_json": structured_result[0],
            "max_result_bytes": structured_result[1],
        }
        request = ModelInferenceStructuredRequest.from_payload(payload)
    else:
        request = (
            ContextualModelInferenceRequest.from_payload(payload)
            if contextual
            else ModelInferenceRequest.from_payload(payload)
        )
    if selected_model_id(request.payload) != model_id:
        raise ValueError
    return request


def _validated_provider_response(
    *,
    result: CapabilityProviderInvocationResult,
    request_schema_id: str,
    request: ModelInferenceRequest
    | ContextualModelInferenceRequest
    | ModelInferenceStructuredRequest,
) -> tuple[str, ModelInferenceResponse | ModelInferenceStructuredResponse | None, str]:
    if type(result) is not CapabilityProviderInvocationResult:
        return "unavailable", None, "unavailable"
    if result.invocation_state in {
        "admission_denied",
        "command_denied",
        "handler_missing",
        "not_routed",
        "payload_invalid",
        "unavailable",
    }:
        return "unavailable", None, "unavailable"
    if result.invocation_state == "outcome_unknown":
        return "outcome_unknown", None, "provider_failed"
    if result.invocation_state == "response_invalid":
        return "response_invalid", None, "response_invalid"
    if result.invocation_state == "provider_failed":
        return "provider_failed", None, "provider_failed"
    if result.invocation_state != "succeeded" or result.response_envelope is None:
        return "unavailable", None, "unavailable"
    try:
        if type(request) is ModelInferenceStructuredRequest:
            if (
                type(result.request_envelope) is not CapabilityInvocationRequestEnvelope
                or result.request_envelope.payload != request.payload
            ):
                raise ValueError
            response = validate_model_infer_structured_result(
                request,
                ModelInferenceStructuredResponse.from_payload(result.response_envelope.data),
            )
        else:
            response = ModelInferenceResponse.from_payload(result.response_envelope.data)
        provider_trace = response.payload.get("provider_trace")
        request_envelope = result.request_envelope
        if provider_trace is not None and (
            type(request_envelope) is not CapabilityInvocationRequestEnvelope
            or provider_trace["provider_id"] != request_envelope.selected_provider_id
            or provider_trace["provider_plugin_id"] != request_envelope.selected_provider_plugin_id
            or provider_trace["request_schema"] != request_schema_id
            or provider_trace["response_schema"] != _response_schema_id(request_schema_id)
        ):
            raise ValueError
    except Exception:
        return "response_invalid", None, "response_invalid"
    if type(response) is ModelInferenceStructuredResponse and response.outcome != "complete":
        return response.outcome, None, "succeeded"
    return "succeeded", response, "succeeded"


def _terminal_metadata(
    result_state: str,
    *,
    provider_failure_code: str | None,
) -> dict[str, str | None]:
    if result_state in _NONCOMPLETE_REASONS:
        return {
            "terminal_state": "failed",
            "terminal_reason": _NONCOMPLETE_REASONS[result_state],
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": None,
        }
    if result_state == "succeeded":
        return {
            "terminal_state": "completed",
            "terminal_reason": MODEL_RESPONSE_VALID_REASON,
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": None,
        }
    if result_state in {"provider_failed", "outcome_unknown"}:
        return {
            "terminal_state": "failed",
            "terminal_reason": MODEL_PROVIDER_FAILED_REASON,
            "provider_error_type": MODEL_PROVIDER_ERROR_TYPE,
            "provider_error_reason": provider_failure_code_or_default(provider_failure_code),
            "response_error": None,
        }
    if result_state == "response_invalid":
        return {
            "terminal_state": "response_invalid",
            "terminal_reason": MODEL_RESPONSE_CONTRACT_INVALID_REASON,
            "provider_error_type": None,
            "provider_error_reason": None,
            "response_error": MODEL_RESPONSE_ERROR_TYPE,
        }
    raise ValueError("Bound model inference unavailable.")


def _is_contextual_child(child: _PresealedModelInferenceChild) -> bool:
    return (
        child.provider_contract.contract_id,
        child.provider_contract.contract_digest,
    ) == (MODEL_INFER_CONTEXTUAL_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST)


def _request_schema_id(child: _PresealedModelInferenceChild) -> str:
    return _BOUND_CONTRACTS[
        (child.provider_contract.contract_id, child.provider_contract.contract_digest)
    ]


def _response_schema_id(request_schema_id: str) -> str:
    return (
        MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID
        if request_schema_id == MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID
        else MODEL_INFER_RESPONSE_SCHEMA_ID
    )


def _typed_bound_request(
    envelope: CapabilityInvocationRequestEnvelope, runtime: PluginRuntimeLoadingResult
):
    payload = envelope.payload
    if "result_schema" in payload:
        matches = tuple(
            sidecar
            for sidecar in runtime.provider_contract_sidecars
            if sidecar.provider_id == envelope.selected_provider_id
            and sidecar.provider_plugin_id == envelope.selected_provider_plugin_id
            and sidecar.capability_name == MODEL_INFER_CAPABILITY_NAME
            and sidecar.steward_plugin_id == MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID
            and sidecar.contract_id == MODEL_INFER_STRUCTURED_CONTRACT_ID
            and sidecar.contract_digest == MODEL_INFER_STRUCTURED_CONTRACT_DIGEST
        )
        if len(matches) != 1:
            raise ValueError
        return ModelInferenceStructuredRequest.from_payload(payload)
    return (
        ContextualModelInferenceRequest.from_payload(payload)
        if any(
            isinstance(block, Mapping) and block.get("type") == "artifact"
            for block in payload.get("input", ())
        )
        else ModelInferenceRequest.from_payload(payload)
    )
