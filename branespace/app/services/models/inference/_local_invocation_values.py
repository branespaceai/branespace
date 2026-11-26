"""Build local text requests and project model invocation results."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from branespace.app.services.governance.capabilities.invocation_envelopes.queries import (
    request_envelope_from_preflight,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    CapabilityProviderTracedInvocationResult,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    PreparedCapabilityProviderInvocation,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
)
from branespace.kernel.domain.capabilities.provider_failures import provider_failure_code_or_default
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_VERSION,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

from . import invocation_events as model_invocation_events
from .dtos import LocalModelInferenceInvocationResult

LOCAL_MODEL_INPUT_EMPTY_REASON = "model input text must be non-empty."


LOCAL_MODEL_INPUT_BLOCKS_EMPTY_REASON = "model input text blocks must be non-empty."


def local_model_inference_request_payload_from_text_blocks(
    *,
    input_text_blocks: Iterable[str],
    model_id: str,
) -> dict[str, Any]:
    normalized_blocks = tuple(input_text_blocks)
    if not normalized_blocks:
        raise ValueError(LOCAL_MODEL_INPUT_BLOCKS_EMPTY_REASON)
    if any(not isinstance(text, str) or not text for text in normalized_blocks):
        raise ValueError(LOCAL_MODEL_INPUT_BLOCKS_EMPTY_REASON)

    payload = {
        "schema_version": MODEL_INFER_REQUEST_SCHEMA_VERSION,
        "input": [
            {
                "type": "text",
                "text": text,
            }
            for text in normalized_blocks
        ],
        "generation": {},
        "model": {
            "requested_model_id": model_id,
        },
        "metadata": {},
    }
    request = ModelInferenceRequest.from_payload(payload)
    compatible_payload = to_json_compatible(request.payload)
    if not isinstance(compatible_payload, dict):
        raise ValueError("model inference request payload must be a JSON object.")
    return compatible_payload


def local_model_inference_request_payload(
    *,
    input_text: str,
    model_id: str,
) -> dict[str, Any]:
    if not isinstance(input_text, str) or not input_text:
        raise ValueError(LOCAL_MODEL_INPUT_EMPTY_REASON)
    return local_model_inference_request_payload_from_text_blocks(
        input_text_blocks=(input_text,),
        model_id=model_id,
    )


def local_model_inference_result_from_trace(
    *,
    traced: CapabilityProviderTracedInvocationResult,
    selected_model_id: str,
) -> LocalModelInferenceInvocationResult:
    invocation = traced.invocation_result
    selected = selected_metadata_from_invocation(invocation)
    return LocalModelInferenceInvocationResult(
        app_home=invocation.app_home,
        invocation_state=invocation.invocation_state,
        invocation_reason=invocation.invocation_reason,
        command_name=invocation.command_name,
        command_origin=invocation.command_origin,
        caller_plugin_id=invocation.caller_plugin_id,
        requested_provider_id=invocation.requested_provider_id,
        selected_provider_id=selected["selected_provider_id"],
        selected_provider_plugin_id=selected["selected_provider_plugin_id"],
        selected_model_id=selected_model_id,
        provider_error_type=invocation.provider_error_type,
        provider_error_reason=invocation.provider_error_reason,
        response_error=invocation.response_error,
        trace_state=traced.trace_state,
        trace_reason=traced.trace_reason,
        trace_event_id=traced.trace_event_id,
        trace_event_sequence=traced.trace_event_sequence,
        text_outputs=text_outputs_from_invocation(invocation),
    )


def selected_metadata_from_invocation(
    result: CapabilityProviderInvocationResult,
) -> dict[str, str | None]:
    request = result.request_envelope
    if request is not None:
        return {
            "selected_provider_id": getattr(request, "selected_provider_id", None),
            "selected_provider_plugin_id": getattr(
                request,
                "selected_provider_plugin_id",
                None,
            ),
        }

    preflight = getattr(result.preparation, "preflight", None)
    return {
        "selected_provider_id": getattr(preflight, "selected_provider_id", None),
        "selected_provider_plugin_id": getattr(
            preflight,
            "selected_provider_plugin_id",
            None,
        ),
    }


def text_outputs_from_invocation(
    result: CapabilityProviderInvocationResult,
) -> tuple[str, ...]:
    if result.response_envelope is None:
        return ()
    try:
        response = ModelInferenceResponse.from_payload(result.response_envelope.data)
    except ModelInferenceContractValidationError:
        return ()
    return response.text_outputs


def _attempt_generic_trace(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    state: str,
    provider_failure_code: str | None,
) -> None:
    try:
        trace_state, trace_reason, provider_error_type, provider_error_reason, response_error = (
            _generic_trace_metadata(
                state,
                provider_failure_code=provider_failure_code,
            )
        )
        preparation = prepared.preparation
        result = CapabilityProviderInvocationResult(
            app_home=preparation.app_home,
            command_name=preparation.command_name,
            command_origin=preparation.command_origin,
            command_allowed=preparation.command_allowed,
            command_reason=preparation.command_reason,
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=preparation.capability_name,
            requested_provider_id=preparation.requested_provider_id,
            invocation_state=trace_state,
            invocation_reason=trace_reason,
            preparation=preparation,
            request_envelope=prepared.request_envelope,
            response_envelope=None,
            provider_error_type=provider_error_type,
            provider_error_reason=provider_error_reason,
            response_error=response_error,
        )
        model_invocation_events.record_bound_inference_trace(prepared, result)
    except Exception:
        return


def _generic_trace_metadata(
    state: str,
    *,
    provider_failure_code: str | None,
) -> tuple[str, str, str | None, str | None, str | None]:
    if state == "succeeded":
        return "succeeded", CAPABILITY_INVOCATION_SUCCEEDED_REASON, None, None, None
    if state in {"provider_failed", "outcome_unknown"}:
        return (
            "provider_failed",
            CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
            CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
            provider_failure_code_or_default(provider_failure_code),
            None,
        )
    if state == "response_invalid":
        return (
            "response_invalid",
            CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
            None,
            None,
            CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
        )
    raise ValueError("Bound inference trace state is unavailable.")


def model_request_payload(
    prepared: PreparedCapabilityProviderInvocation,
    original_payload: Any,
) -> Any:
    if prepared.request_envelope is not None:
        return prepared.request_envelope.payload
    return original_payload


def scoped_model_authority_route_eligible(
    prepared: PreparedCapabilityProviderInvocation,
) -> bool:
    preparation = prepared.preparation
    preflight = preparation.preflight
    if preflight is None or preparation.app_home is None:
        return False
    return (
        preflight.route_state == "selected"
        and preflight.caller_active
        and preflight.caller_declares_capability
        and preflight.selected_provider_handler_registered is True
        and preflight.selected_provider_id is not None
        and preflight.selected_provider_plugin_id is not None
        and preflight.selected_capability_name == MODEL_INFER_CAPABILITY_NAME
        and preflight.selected_risk_class is not None
    )


def prepared_with_scoped_model_authority(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    request: ModelInferenceRequest | ContextualModelInferenceRequest,
    reason: str,
) -> PreparedCapabilityProviderInvocation:
    request_envelope = prepared.request_envelope
    if request_envelope is None:
        request_envelope = request_envelope_from_preflight(
            preflight=prepared.preparation.preflight,
            payload=request.payload,
        )

    preparation = replace(
        prepared.preparation,
        preparation_state="ready",
        preparation_reason=reason,
        request_envelope=request_envelope,
    )
    return replace(
        prepared,
        preparation=preparation,
        request_envelope=request_envelope,
    )


def _is_contextual_model_request_payload(payload: Any) -> bool:
    if not isinstance(payload, Mapping):
        return False
    blocks = payload.get("input")
    if not isinstance(blocks, Sequence) or isinstance(blocks, str | bytes | bytearray):
        return False
    return any(isinstance(block, Mapping) and block.get("type") == "artifact" for block in blocks)


def prepared_with_model_preparation_state(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    state: str,
    reason: str,
    request_envelope: Any | None,
) -> PreparedCapabilityProviderInvocation:
    preparation = replace(
        prepared.preparation,
        preparation_state=state,
        preparation_reason=reason,
        request_envelope=request_envelope,
    )
    return replace(prepared, preparation=preparation, request_envelope=request_envelope)


def _model_response_invalid_result(
    *,
    result: CapabilityProviderInvocationResult,
    reason: str,
) -> CapabilityProviderInvocationResult:
    return replace(
        result,
        invocation_state="response_invalid",
        invocation_reason=reason,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=reason,
    )
