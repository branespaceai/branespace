from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any, Protocol

from branespace.kernel.domain.governance.permissions import (
    PermissionGrantRecord,
    PermissionGrantStatus,
    RiskClass,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.substrate.events import Event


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


class PermissionGrantReadError(RuntimeError):
    """Generic grants cannot be reconciled with their canonical permission facts."""


@dataclass(frozen=True)
class PermissionGrantAuditReadResult:
    sequence: int
    event_id: str
    event_type: str
    created_at: str
    event: Event | None
    error: str | None


class PermissionGrantCurrentReader(PermissionGrantStore, Protocol):
    """Canonical current authority and bounded, content-free audit diagnostics."""

    def list_filtered_grants(
        self,
        *,
        caller_plugin_id: str | None = None,
        capability_name: str | None = None,
        status: PermissionGrantStatus | None = None,
        limit: int = 100,
    ) -> tuple[PermissionGrantRecord, ...]: ...

    def read_audit_after(
        self, *, after_sequence: int, limit: int
    ) -> tuple[PermissionGrantAuditReadResult, ...]: ...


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


class ScopedPermissionGrantReadError(RuntimeError):
    """A scoped grant projection cannot be reconciled with canonical authority."""


class ScopedPermissionGrantCurrentReader(Protocol):
    """Exact revision reads used by retained model, tool and connection authority."""

    def get_current_with_event_revision(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope_digest: str,
    ) -> tuple[ScopedPermissionGrantRecord | None, int | None]: ...

    def list_current_grants(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        status: ScopedPermissionGrantStatus,
        limit: int,
        authority_scope_schema_id: str | None = None,
    ) -> tuple[ScopedPermissionGrantRecord, ...]:
        """Bounded exact-filter rows, ordered by scope schema and digest.

        The optional exact schema filter applies before the bound.
        Each returned projection must agree with its latest canonical fact in
        one coherent snapshot. Invalid evidence fails the whole read. This is
        discovery, not proof that a missing projection's authority never existed.
        """
        ...


_GRANT_FIELDS = tuple(field.name for field in fields(ScopedPermissionGrant))


def validate_current_grant_records(unique, result):
    """Verify the canonical row and revision for each requested grant."""
    if type(result) is not tuple or len(result) != len(unique):
        raise ScopedPermissionGrantReadError("Scoped grant set is incomplete.")
    for grant, pair in zip(unique, result, strict=True):
        if type(pair) is not tuple or len(pair) != 2:
            raise ScopedPermissionGrantReadError("Scoped grant set is invalid.")
        record, revision = pair
        if record is None and revision is None:
            continue
        if (
            type(record) is not ScopedPermissionGrantRecord
            or any(getattr(record, name) != getattr(grant, name) for name in _GRANT_FIELDS)
            or type(revision) is not int
            or not 0 < revision < 2**63
        ):
            raise ScopedPermissionGrantReadError("Scoped grant set has inconsistent evidence.")


class ScopedPermissionGrantSetReader(Protocol):
    """Optional set acquisition beside the existing exact single-key reader.

    All records are reconciled with canonical events in one coherent snapshot,
    in selector order. Invalid evidence rejects the whole result. Empty input
    does no work; native statement chunking must not truncate the set. The
    result contains raw records and revisions, never a permission decision.
    """

    def get_current_set_with_event_revisions(
        self, *, grants: tuple[ScopedPermissionGrant, ...]
    ) -> tuple[tuple[ScopedPermissionGrantRecord | None, int | None], ...]: ...
