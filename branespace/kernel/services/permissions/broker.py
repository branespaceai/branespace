from __future__ import annotations

from collections.abc import Iterable

from branespace.kernel.domain.permissions import (
    PermissionDecision,
    PermissionGrant,
    PermissionRequest,
    RiskClass,
)
from branespace.kernel.services.capabilities.registry import CapabilityRegistry


class PermissionBroker:
    def __init__(
        self,
        *,
        capabilities: CapabilityRegistry,
        grants: Iterable[PermissionGrant] = (),
    ) -> None:
        self._capabilities = capabilities
        self._grants = frozenset(grants)

    def decide(self, request: PermissionRequest) -> PermissionDecision:
        if not self._capabilities.providers_for(request.capability_name):
            return deny(request, "capability has no registered provider.")

        if matching_grant(request) in self._grants:
            return allow(request, "explicit grant matched.")

        if request.risk_class is RiskClass.LOW:
            return allow(request, "declared low-risk capability allowed.")

        return deny(
            request,
            f"risk class {request.risk_class.value} requires an explicit grant.",
        )


def matching_grant(request: PermissionRequest) -> PermissionGrant:
    return PermissionGrant(
        caller_plugin_id=request.caller_plugin_id,
        capability_name=request.capability_name,
        risk_class=request.risk_class,
    )


def allow(request: PermissionRequest, reason: str) -> PermissionDecision:
    return PermissionDecision(request=request, allowed=True, reason=reason)


def deny(request: PermissionRequest, reason: str) -> PermissionDecision:
    return PermissionDecision(request=request, allowed=False, reason=reason)
