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


class PermissionGrantReader(Protocol):
    def list_permission_grants(
        self,
        *,
        caller_plugin_id: str | None,
        capability_name: str | None,
        limit: int,
    ) -> PermissionGrantListProjection: ...
