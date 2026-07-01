from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from branespace.app.services.capability_invocation_traces import (
    CapabilityProviderTracedInvocationResult,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.capability_invocations import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
)


def invoke_model_inference_with_trace(
    *,
    home: Path | None,
    caller_plugin_id: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityProviderTracedInvocationResult:
    invocation_result = invoke_model_inference(
        home=home,
        caller_plugin_id=caller_plugin_id,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
    )
    return trace_capability_provider_invocation_result(invocation_result)


def invoke_model_inference(
    *,
    home: Path | None,
    caller_plugin_id: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityProviderInvocationResult:
    prepared = prepare_capability_provider_invocation(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
    )
    if prepared.preparation.preparation_state != "ready":
        return invoke_prepared_capability_provider(prepared)

    request_envelope = prepared.request_envelope
    if request_envelope is None:
        return invoke_prepared_capability_provider(prepared)

    try:
        ModelInferenceRequest.from_payload(request_envelope.payload)
    except ModelInferenceContractValidationError as exc:
        return _model_request_invalid_result(prepared=prepared, reason=str(exc))

    result = invoke_prepared_capability_provider(prepared)
    if result.invocation_state != "succeeded" or result.response_envelope is None:
        return result

    try:
        ModelInferenceResponse.from_payload(result.response_envelope.data)
    except ModelInferenceContractValidationError as exc:
        return _model_response_invalid_result(result=result, reason=str(exc))

    return result


def _model_request_invalid_result(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    reason: str,
) -> CapabilityProviderInvocationResult:
    preparation = prepared.preparation
    return CapabilityProviderInvocationResult(
        app_home=preparation.app_home,
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        command_allowed=preparation.command_allowed,
        command_reason=preparation.command_reason,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        invocation_state="payload_invalid",
        invocation_reason=reason,
        preparation=preparation,
        request_envelope=prepared.request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def _model_response_invalid_result(
    *,
    result: CapabilityProviderInvocationResult,
    reason: str,
) -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=result.app_home,
        command_name=result.command_name,
        command_origin=result.command_origin,
        command_allowed=result.command_allowed,
        command_reason=result.command_reason,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        requested_provider_id=result.requested_provider_id,
        invocation_state="response_invalid",
        invocation_reason=reason,
        preparation=result.preparation,
        request_envelope=result.request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=reason,
    )
