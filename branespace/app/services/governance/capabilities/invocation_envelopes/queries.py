from __future__ import annotations

from collections.abc import Iterable
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.governance.capabilities.admissions.observations import (
    PermissionAdmissionObservation,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
    decide_capability_invocation_command,
    generic_capability_invocation_unsupported_reason,
    inspect_capability_invocation_preflight,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationValidationError,
    freeze_invocation_json_object,
)
from branespace.kernel.domain.capabilities.capability_routing import (
    CapabilityRouteRequest,
)
from branespace.kernel.domain.governance.permissions import PermissionRequest

from .dtos import CapabilityInvocationEnvelopePreparationResult


def prepare_capability_invocation_envelope(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    runtime_loading_result: Any | None = None,
    storage_provider=None,
    _permission_observation: PermissionAdmissionObservation | None = None,
    _permission_reader=None,
) -> CapabilityInvocationEnvelopePreparationResult:
    command_decision = decide_capability_invocation_command(
        command_origin=command_origin,
    )

    if not command_decision.allowed:
        return CapabilityInvocationEnvelopePreparationResult(
            app_home=None,
            command_name=command_decision.command_name,
            command_origin=command_decision.origin,
            command_allowed=False,
            command_reason=command_decision.reason,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            requested_provider_id=provider_id,
            preparation_state="command_denied",
            preparation_reason=command_decision.reason,
            payload_error=None,
            preflight=None,
            request_envelope=None,
        )

    unsupported_reason = generic_capability_invocation_unsupported_reason(capability_name)
    if unsupported_reason is not None:
        return CapabilityInvocationEnvelopePreparationResult(
            app_home=None,
            command_name=command_decision.command_name,
            command_origin=command_decision.origin,
            command_allowed=False,
            command_reason=unsupported_reason,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            requested_provider_id=provider_id,
            preparation_state="command_denied",
            preparation_reason=unsupported_reason,
            payload_error=None,
            preflight=None,
            request_envelope=None,
        )

    permission_request = PermissionRequest(
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
    )
    route_request = CapabilityRouteRequest(
        capability_name=capability_name,
        provider_id=provider_id,
    )

    try:
        frozen_payload = freeze_invocation_json_object("payload", payload)
    except CapabilityInvocationValidationError as exc:
        return CapabilityInvocationEnvelopePreparationResult(
            app_home=None,
            command_name=command_decision.command_name,
            command_origin=command_decision.origin,
            command_allowed=True,
            command_reason=command_decision.reason,
            caller_plugin_id=permission_request.caller_plugin_id,
            capability_name=permission_request.capability_name,
            requested_provider_id=route_request.provider_id,
            preparation_state="payload_invalid",
            preparation_reason=str(exc),
            payload_error=str(exc),
            preflight=None,
            request_envelope=None,
        )

    preflight = inspect_capability_invocation_preflight(
        home=home,
        caller_plugin_id=permission_request.caller_plugin_id,
        capability_name=permission_request.capability_name,
        command_origin=command_decision.origin,
        provider_id=route_request.provider_id,
        plugin_source_roots=plugin_source_roots,
        runtime_loading_result=runtime_loading_result,
        storage_provider=storage_provider,
        _permission_observation=_permission_observation,
        _permission_reader=(
            None
            if _permission_reader is None
            else partial(_permission_reader, request_payload=frozen_payload)
        ),
    )

    with runtime_result_handoff(
        preflight.runtime_loading_result, owned=runtime_loading_result is None
    ):
        if preflight.preflight_state != "ready":
            return result_without_envelope(
                command_reason=command_decision.reason,
                preflight=preflight,
            )

        request_envelope = request_envelope_from_preflight(
            preflight=preflight,
            payload=frozen_payload,
        )
        return CapabilityInvocationEnvelopePreparationResult(
            app_home=preflight.app_home,
            command_name=preflight.command_name,
            command_origin=preflight.command_origin,
            command_allowed=True,
            command_reason=command_decision.reason,
            caller_plugin_id=preflight.caller_plugin_id,
            capability_name=preflight.capability_name,
            requested_provider_id=preflight.requested_provider_id,
            preparation_state="ready",
            preparation_reason=preflight.preflight_reason,
            payload_error=None,
            preflight=preflight,
            request_envelope=request_envelope,
        )


def result_without_envelope(
    *,
    command_reason: str,
    preflight: CapabilityInvocationPreflightInspectionResult,
) -> CapabilityInvocationEnvelopePreparationResult:
    return CapabilityInvocationEnvelopePreparationResult(
        app_home=preflight.app_home,
        command_name=preflight.command_name,
        command_origin=preflight.command_origin,
        command_allowed=preflight.command_allowed,
        command_reason=command_reason,
        caller_plugin_id=preflight.caller_plugin_id,
        capability_name=preflight.capability_name,
        requested_provider_id=preflight.requested_provider_id,
        preparation_state=preflight.preflight_state,
        preparation_reason=preflight.preflight_reason,
        payload_error=None,
        preflight=preflight,
        request_envelope=None,
    )


def request_envelope_from_preflight(
    *,
    preflight: CapabilityInvocationPreflightInspectionResult,
    payload: Any,
) -> CapabilityInvocationRequestEnvelope:
    if (
        preflight.selected_provider_id is None
        or preflight.selected_provider_plugin_id is None
        or preflight.selected_capability_name is None
        or preflight.selected_risk_class is None
    ):
        raise CapabilityInvocationValidationError(
            "ready preflight must include selected provider metadata."
        )
    return CapabilityInvocationRequestEnvelope(
        invocation_id=str(uuid4()),
        command_name=preflight.command_name,
        command_origin=preflight.command_origin,
        caller_plugin_id=preflight.caller_plugin_id,
        capability_name=preflight.capability_name,
        requested_provider_id=preflight.requested_provider_id,
        selected_provider_id=preflight.selected_provider_id,
        selected_provider_plugin_id=preflight.selected_provider_plugin_id,
        selected_capability_name=preflight.selected_capability_name,
        selected_risk_class=preflight.selected_risk_class,
        payload=payload,
    )
