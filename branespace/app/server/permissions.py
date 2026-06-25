from __future__ import annotations

from pathlib import Path

from branespace.app.services.permissions import (
    PermissionGrantListResult,
    list_permission_grants,
)
from branespace.surfaces.http.contracts.permissions import (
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
