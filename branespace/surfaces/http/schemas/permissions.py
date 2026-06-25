from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.permissions import (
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
