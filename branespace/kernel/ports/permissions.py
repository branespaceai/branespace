from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.permissions import PermissionGrantRecord, RiskClass


class PermissionGrantStore(Protocol):
    def grant(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        granted_by: str | None,
    ) -> PermissionGrantRecord: ...

    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        revoked_by: str | None,
    ) -> PermissionGrantRecord: ...

    def get(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
    ) -> PermissionGrantRecord | None: ...

    def list_grants(self) -> tuple[PermissionGrantRecord, ...]: ...

    def list_active_grants(self) -> tuple[PermissionGrantRecord, ...]: ...
