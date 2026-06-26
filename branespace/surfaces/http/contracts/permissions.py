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
