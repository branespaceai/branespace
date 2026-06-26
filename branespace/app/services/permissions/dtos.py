from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PermissionGrantCommandResult:
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    granted_by: str | None
    granted_at: str
    status: str
    revoked_by: str | None
    revoked_at: str | None
    already_granted: bool
    reactivated: bool


@dataclass(frozen=True)
class PermissionRevokeCommandResult:
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    status: str
    revoked_by: str | None
    revoked_at: str | None
    grant_found: bool
    already_revoked: bool


@dataclass(frozen=True)
class PermissionGrantResult:
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    granted_by: str | None
    granted_at: str
    status: str
    revoked_by: str | None
    revoked_at: str | None


@dataclass(frozen=True)
class PermissionGrantListResult:
    app_home: Path
    database_error: str | None
    caller_plugin_id: str | None
    capability_name: str | None
    limit: int
    returned_count: int
    grants: tuple[PermissionGrantResult, ...]


@dataclass(frozen=True)
class PermissionGrantAuditEntry:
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
class InvalidPermissionGrantAuditEntry:
    sequence: int
    event_id: str
    created_at: str
    event_type: str
    error: str


@dataclass(frozen=True)
class PermissionGrantAuditListResult:
    app_home: Path
    database_error: str | None
    after_sequence: int
    limit: int
    caller_plugin_id: str | None
    capability_name: str | None
    returned_count: int
    invalid_entry_count: int
    entries: tuple[PermissionGrantAuditEntry, ...]
    invalid_entries: tuple[InvalidPermissionGrantAuditEntry, ...]


@dataclass(frozen=True)
class PermissionDecisionInspectionResult:
    app_home: Path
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
