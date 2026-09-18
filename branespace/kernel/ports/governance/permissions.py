from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.governance.permissions import (
    PermissionGrantRecord,
    RiskClass,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantRecord,
)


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


class ScopedPermissionGrantStore(Protocol):
    def grant(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope: Mapping[str, Any],
        authority_scope_digest: str,
        granted_by: str | None,
    ) -> ScopedPermissionGrantRecord: ...

    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope_digest: str,
        revoked_by: str | None,
    ) -> ScopedPermissionGrantRecord: ...

    def get(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope_digest: str,
    ) -> ScopedPermissionGrantRecord | None: ...
