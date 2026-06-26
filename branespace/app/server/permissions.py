from __future__ import annotations

from pathlib import Path

from branespace.app.services.permissions import (
    InvalidPermissionGrantAuditEntry,
    PermissionGrantAuditEntry,
    PermissionGrantAuditListResult,
    PermissionGrantListResult,
    list_permission_grant_audit_entries,
    list_permission_grants,
)
from branespace.surfaces.http.contracts.permissions import (
    InvalidPermissionGrantAuditEntryProjection,
    PermissionGrantAuditEntryProjection,
    PermissionGrantAuditListProjection,
    PermissionGrantListProjection,
    PermissionGrantProjection,
)


class AppPermissionGrantReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def list_permission_grants(
        self,
        *,
        caller_plugin_id: str | None,
        capability_name: str | None,
        limit: int,
    ) -> PermissionGrantListProjection:
        return permission_grant_list_projection_from_result(
            list_permission_grants(
                home=self._app_home,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                limit=limit,
            )
        )


class AppPermissionGrantAuditReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def list_audit_entries(
        self,
        *,
        after_sequence: int,
        limit: int,
        caller_plugin_id: str | None,
        capability_name: str | None,
    ) -> PermissionGrantAuditListProjection:
        return permission_grant_audit_list_projection_from_result(
            list_permission_grant_audit_entries(
                home=self._app_home,
                after_sequence=after_sequence,
                limit=limit,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
            )
        )


def permission_grant_list_projection_from_result(
    result: PermissionGrantListResult,
) -> PermissionGrantListProjection:
    return PermissionGrantListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        limit=result.limit,
        returned_count=result.returned_count,
        grants=tuple(
            PermissionGrantProjection(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                granted_by=grant.granted_by,
                granted_at=grant.granted_at,
                status=grant.status,
                revoked_by=grant.revoked_by,
                revoked_at=grant.revoked_at,
            )
            for grant in result.grants
        ),
    )


def permission_grant_audit_list_projection_from_result(
    result: PermissionGrantAuditListResult,
) -> PermissionGrantAuditListProjection:
    return PermissionGrantAuditListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        after_sequence=result.after_sequence,
        limit=result.limit,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        returned_count=result.returned_count,
        invalid_entry_count=result.invalid_entry_count,
        entries=tuple(
            permission_grant_audit_entry_projection_from_entry(entry) for entry in result.entries
        ),
        invalid_entries=tuple(
            invalid_permission_grant_audit_entry_projection_from_entry(invalid_entry)
            for invalid_entry in result.invalid_entries
        ),
    )


def permission_grant_audit_entry_projection_from_entry(
    entry: PermissionGrantAuditEntry,
) -> PermissionGrantAuditEntryProjection:
    return PermissionGrantAuditEntryProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        actor_id=entry.actor_id,
        source=entry.source,
        created_at=entry.created_at,
        action=entry.action,
        caller_plugin_id=entry.caller_plugin_id,
        capability_name=entry.capability_name,
        risk_class=entry.risk_class,
    )


def invalid_permission_grant_audit_entry_projection_from_entry(
    entry: InvalidPermissionGrantAuditEntry,
) -> InvalidPermissionGrantAuditEntryProjection:
    return InvalidPermissionGrantAuditEntryProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        created_at=entry.created_at,
        event_type=entry.event_type,
        error=entry.error,
    )
