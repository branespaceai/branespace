"""Prepared invocation identity checks and bounded pre-dispatch outcomes."""

from collections.abc import Callable
from typing import Any

from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)

from .diagnostics import report_invocation_failure
from .dtos import CapabilityProviderInvocationResult, PreparedCapabilityProviderInvocation


def _pre_handler_revalidation_result(
    *,
    preparation: Any,
    request_envelope: CapabilityInvocationRequestEnvelope,
    pre_handler_check: Callable[[], str | None] | None,
) -> CapabilityProviderInvocationResult | None:
    if pre_handler_check is None:
        return None
    error = None
    try:
        pre_handler_failure = pre_handler_check()
    except Exception as caught:
        error = caught
        pre_handler_failure = "unavailable"
    if pre_handler_failure is None:
        return None
    authority_denied = pre_handler_failure == "authority_denied"
    if pre_handler_failure == "superseded":
        reason = "Request superseded before provider dispatch."
    else:
        reason = (
            "pre-handler authority revalidation denied."
            if authority_denied
            else "pre-handler revalidation unavailable."
        )
        report_invocation_failure(
            invocation_id=request_envelope.invocation_id,
            phase="pre_handler",
            outcome="admission_denied" if authority_denied else "unavailable",
            error=error,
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
        invocation_state=("admission_denied" if authority_denied else "unavailable"),
        invocation_reason=reason,
        preparation=preparation,
        request_envelope=request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def prepared_capability_name(prepared: PreparedCapabilityProviderInvocation) -> str | None:
    request_envelope = prepared.request_envelope
    if isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        return request_envelope.selected_capability_name
    return getattr(prepared.preparation, "capability_name", None)


def prepared_unsupported_capability_name(
    prepared: PreparedCapabilityProviderInvocation,
) -> str | None:
    request_envelope = prepared.request_envelope
    candidates = [getattr(prepared.preparation, "capability_name", None)]
    if isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        candidates.extend(
            (
                request_envelope.capability_name,
                request_envelope.selected_capability_name,
            )
        )
    for candidate in candidates:
        if (
            isinstance(candidate, str)
            and generic_capability_invocation_unsupported_reason(candidate) is not None
        ):
            return candidate
    return None


def prepared_has_capability_name(
    prepared: PreparedCapabilityProviderInvocation,
    capability_name: str,
) -> bool:
    if getattr(prepared.preparation, "capability_name", None) == capability_name:
        return True
    request_envelope = prepared.request_envelope
    return isinstance(request_envelope, CapabilityInvocationRequestEnvelope) and (
        request_envelope.capability_name == capability_name
        or request_envelope.selected_capability_name == capability_name
    )


class _ProviderEntryObservation:
    """One host invocation's entry/refusal bookkeeping; never a durable verdict."""

    def __init__(self, invocation_id, binding):
        self.invocation_id, self.binding = invocation_id, binding
        self.entered = self.refused = self.failed = False

    def require(self, request, binding):
        if request.invocation_id != self.invocation_id or binding is not self.binding:
            raise ValueError("Provider entry observation differs.")

    @property
    def confirmed_no_entry(self):
        return self.refused and not self.entered and not self.failed
