from __future__ import annotations

from collections.abc import Iterable

from branespace.kernel.domain.governance.permissions import (
    PermissionDecision,
    PermissionGrant,
    PermissionRequest,
    PermissionValidationError,
    RiskClass,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    CapabilityAmbiguityError,
    CapabilityNotFoundError,
)


class PermissionBroker:
    def __init__(
        self,
        *,
        active_capabilities: ActiveCapabilityRegistry,
        grants: Iterable[PermissionGrant] = (),
    ) -> None:
        self._active_capabilities = active_capabilities
        self._grants = frozenset(grants)

    def decide(self, request: PermissionRequest) -> PermissionDecision:
        try:
            descriptor = self._active_capabilities.descriptor_for(request.capability_name)
        except CapabilityNotFoundError:
            return deny(request, "capability has no registered provider.")
        except CapabilityAmbiguityError:
            return deny(request, "capability has multiple registered providers.")

        return self._decide_against_descriptor(request, descriptor)

    def decide_for_provider(
        self,
        request: PermissionRequest,
        provider: ActiveCapabilityProviderDescriptor,
    ) -> PermissionDecision:
        if not isinstance(provider, ActiveCapabilityProviderDescriptor):
            raise PermissionValidationError(
                "provider must be an ActiveCapabilityProviderDescriptor."
            )
        if provider.capability_name != request.capability_name:
            return deny(request, "selected provider does not provide requested capability.")
        if provider not in self._active_capabilities.descriptors_for(request.capability_name):
            return deny(request, "selected provider is not registered.")

        return self._decide_against_descriptor(request, provider)

    def _decide_against_descriptor(
        self,
        request: PermissionRequest,
        descriptor: ActiveCapabilityProviderDescriptor,
    ) -> PermissionDecision:
        if not self._active_capabilities.has_plugin(request.caller_plugin_id):
            return deny(request, "caller plugin is not registered.")

        if not self._active_capabilities.plugin_requires(
            request.caller_plugin_id,
            request.capability_name,
        ):
            return deny(request, "caller plugin did not declare required capability.")

        if matching_grant(request, descriptor) in self._grants:
            return allow(request, "explicit grant matched.")

        if descriptor.risk_class is RiskClass.LOW:
            return allow(request, "declared low-risk capability allowed.")

        return deny(
            request,
            f"risk class {descriptor.risk_class.value} requires an explicit grant.",
        )


def matching_grant(
    request: PermissionRequest,
    descriptor: ActiveCapabilityProviderDescriptor,
) -> PermissionGrant:
    return PermissionGrant(
        caller_plugin_id=request.caller_plugin_id,
        capability_name=request.capability_name,
        risk_class=descriptor.risk_class,
    )


def allow(request: PermissionRequest, reason: str) -> PermissionDecision:
    return PermissionDecision(request=request, allowed=True, reason=reason)


def deny(request: PermissionRequest, reason: str) -> PermissionDecision:
    return PermissionDecision(request=request, allowed=False, reason=reason)
