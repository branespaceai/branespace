from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.capability_invocation_envelopes.queries import (
    request_envelope_from_preflight,
)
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
from branespace.app.services.plugin_runtime import (
    ModelInferenceProviderAuthorityDescriptor,
    load_plugin_runtime_providers,
)
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
)

from .authority import decide_model_inference_authority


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

    if prepared.preparation.preparation_state in {"command_denied", "payload_invalid"}:
        return invoke_prepared_capability_provider(prepared)

    authority = selected_model_inference_authority(prepared)
    if authority is not None:
        if not scoped_model_authority_route_eligible(prepared):
            return invoke_prepared_capability_provider(prepared)
        try:
            request = ModelInferenceRequest.from_payload(model_request_payload(prepared, payload))
        except ModelInferenceContractValidationError as exc:
            return _model_request_invalid_result(prepared=prepared, reason=str(exc))

        decision = decide_model_inference_authority(
            app_home=prepared.preparation.app_home,
            caller_plugin_id=prepared.preparation.caller_plugin_id,
            selected_provider_id=prepared.preparation.preflight.selected_provider_id,
            selected_provider_plugin_id=prepared.preparation.preflight.selected_provider_plugin_id,
            selected_risk_class=prepared.preparation.preflight.selected_risk_class,
            request=request,
            authority=authority,
        )
        if not decision.allowed:
            return _model_authority_denied_result(
                prepared=prepared,
                reason=decision.reason,
            )
        prepared = prepared_with_scoped_model_authority(
            prepared=prepared,
            request=request,
            reason=decision.reason,
        )
    elif prepared.preparation.preparation_state != "ready":
        return invoke_prepared_capability_provider(prepared)

    request_envelope = prepared.request_envelope
    if request_envelope is None:
        return invoke_prepared_capability_provider(prepared)

    if authority is None:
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


def model_request_payload(
    prepared: PreparedCapabilityProviderInvocation,
    original_payload: Any,
) -> Any:
    if prepared.request_envelope is not None:
        return prepared.request_envelope.payload
    return original_payload


def selected_model_inference_authority(
    prepared: PreparedCapabilityProviderInvocation,
) -> ModelInferenceProviderAuthorityDescriptor | None:
    preparation = prepared.preparation
    preflight = preparation.preflight
    if (
        preflight is None
        or preparation.app_home is None
        or preflight.selected_provider_id is None
        or preflight.selected_provider_plugin_id is None
    ):
        return None

    runtime = load_plugin_runtime_providers(
        home=preparation.app_home,
        plugin_source_roots=prepared.plugin_source_roots,
    )
    for authority in runtime.model_inference_authorities:
        if (
            authority.provider_id == preflight.selected_provider_id
            and authority.provider_plugin_id == preflight.selected_provider_plugin_id
        ):
            return authority
    return None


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
    request: ModelInferenceRequest,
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


def _model_authority_denied_result(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    reason: str,
) -> CapabilityProviderInvocationResult:
    preparation = replace(
        prepared.preparation,
        preparation_state="admission_denied",
        preparation_reason=reason,
        request_envelope=None,
    )
    return CapabilityProviderInvocationResult(
        app_home=preparation.app_home,
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        command_allowed=preparation.command_allowed,
        command_reason=preparation.command_reason,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        invocation_state="admission_denied",
        invocation_reason=reason,
        preparation=preparation,
        request_envelope=None,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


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
