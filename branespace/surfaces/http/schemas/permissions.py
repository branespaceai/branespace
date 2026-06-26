from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.permissions import (
    InvalidPermissionGrantAuditEntryProjection,
    PermissionGrantAuditEntryProjection,
    PermissionGrantAuditListProjection,
    PermissionGrantListProjection,
    PermissionGrantProjection,
)


class PermissionGrantResponse(BaseModel):
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    granted_by: str | None
    granted_at: str
    status: str
    revoked_by: str | None
    revoked_at: str | None

    @classmethod
    def from_projection(
        cls,
        grant: PermissionGrantProjection,
    ) -> PermissionGrantResponse:
        return cls(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            granted_by=grant.granted_by,
            granted_at=grant.granted_at,
            status=grant.status,
            revoked_by=grant.revoked_by,
            revoked_at=grant.revoked_at,
        )


class PermissionGrantListResponse(BaseModel):
    app_home: str
    database_error: str | None
    caller_plugin_id: str | None
    capability_name: str | None
    limit: int
    returned_count: int
    grants: tuple[PermissionGrantResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: PermissionGrantListProjection,
    ) -> PermissionGrantListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            limit=projection.limit,
            returned_count=projection.returned_count,
            grants=tuple(
                PermissionGrantResponse.from_projection(grant) for grant in projection.grants
            ),
        )


class PermissionGrantAuditEntryResponse(BaseModel):
    sequence: int
    event_id: str
    actor_id: str | None
    source: str
    created_at: str
    action: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str

    @classmethod
    def from_projection(
        cls,
        projection: PermissionGrantAuditEntryProjection,
    ) -> PermissionGrantAuditEntryResponse:
        return cls(
            sequence=projection.sequence,
            event_id=projection.event_id,
            actor_id=projection.actor_id,
            source=projection.source,
            created_at=projection.created_at,
            action=projection.action,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            risk_class=projection.risk_class,
        )


class InvalidPermissionGrantAuditEntryResponse(BaseModel):
    sequence: int
    event_id: str
    created_at: str
    event_type: str
    error: str

    @classmethod
    def from_projection(
        cls,
        projection: InvalidPermissionGrantAuditEntryProjection,
    ) -> InvalidPermissionGrantAuditEntryResponse:
        return cls(
            sequence=projection.sequence,
            event_id=projection.event_id,
            created_at=projection.created_at,
            event_type=projection.event_type,
            error=projection.error,
        )


class PermissionGrantAuditListResponse(BaseModel):
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    caller_plugin_id: str | None
    capability_name: str | None
    returned_count: int
    invalid_entry_count: int
    entries: tuple[PermissionGrantAuditEntryResponse, ...]
    invalid_entries: tuple[InvalidPermissionGrantAuditEntryResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: PermissionGrantAuditListProjection,
    ) -> PermissionGrantAuditListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            after_sequence=projection.after_sequence,
            limit=projection.limit,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            returned_count=projection.returned_count,
            invalid_entry_count=projection.invalid_entry_count,
            entries=tuple(
                PermissionGrantAuditEntryResponse.from_projection(entry)
                for entry in projection.entries
            ),
            invalid_entries=tuple(
                InvalidPermissionGrantAuditEntryResponse.from_projection(invalid_entry)
                for invalid_entry in projection.invalid_entries
            ),
        )
