from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PermissionGrantProjection:
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    granted_by: str | None
    granted_at: str
    status: str
    revoked_by: str | None
    revoked_at: str | None


@dataclass(frozen=True)
class PermissionGrantListProjection:
    app_home: str
    database_error: str | None
    caller_plugin_id: str | None
    capability_name: str | None
    limit: int
    returned_count: int
    grants: tuple[PermissionGrantProjection, ...]


@dataclass(frozen=True)
class PermissionGrantAuditEntryProjection:
    sequence: int
    event_id: str
    actor_id: str | None
    source: str
    created_at: str
    action: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class InvalidPermissionGrantAuditEntryProjection:
    sequence: int
    event_id: str
    created_at: str
    event_type: str
    error: str


@dataclass(frozen=True)
class PermissionGrantAuditListProjection:
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    caller_plugin_id: str | None
    capability_name: str | None
    returned_count: int
    invalid_entry_count: int
    entries: tuple[PermissionGrantAuditEntryProjection, ...]
    invalid_entries: tuple[InvalidPermissionGrantAuditEntryProjection, ...]


@dataclass(frozen=True)
class PermissionDecisionProjection:
    app_home: str
    database_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    caller_plugin_id: str
    capability_name: str
    decision_available: bool
    allowed: bool | None
    reason: str | None
    provider_status: str
    provider_count: int
    provider_id: str | None
    provider_plugin_id: str | None
    risk_class: str | None
    caller_active: bool
    caller_declares_capability: bool


class PermissionGrantReader(Protocol):
    def list_permission_grants(
        self,
        *,
        caller_plugin_id: str | None,
        capability_name: str | None,
        limit: int,
    ) -> PermissionGrantListProjection: ...


class PermissionGrantAuditReader(Protocol):
    def list_audit_entries(
        self,
        *,
        after_sequence: int,
        limit: int,
        caller_plugin_id: str | None,
        capability_name: str | None,
    ) -> PermissionGrantAuditListProjection: ...


class PermissionDecisionReader(Protocol):
    def inspect_decision(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
    ) -> PermissionDecisionProjection: ...
