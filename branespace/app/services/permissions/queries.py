from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.permissions.store import (
    PermissionGrantReadError,
    read_permission_grants,
)
from branespace.kernel.domain.governance.permissions import (
    PermissionGrantRecord,
    PermissionValidationError,
    require_non_empty,
)

from .dtos import PermissionGrantListResult, PermissionGrantResult

DEFAULT_PERMISSION_GRANT_LIMIT = 50
MAX_PERMISSION_GRANT_LIMIT = 100


def list_permission_grants(
    *,
    home: Path | None,
    caller_plugin_id: str | None = None,
    capability_name: str | None = None,
    limit: int = DEFAULT_PERMISSION_GRANT_LIMIT,
) -> PermissionGrantListResult:
    app_home = resolve_home(home)
    normalized_caller_plugin_id = validate_optional_filter(
        "caller_plugin_id",
        caller_plugin_id,
    )
    normalized_capability_name = validate_optional_filter(
        "capability_name",
        capability_name,
    )
    normalized_limit = validate_limit(limit)
    db_path = database_path(app_home)

    if not db_path.is_file():
        return PermissionGrantListResult(
            app_home=app_home,
            database_error="database missing",
            caller_plugin_id=normalized_caller_plugin_id,
            capability_name=normalized_capability_name,
            limit=normalized_limit,
            returned_count=0,
            grants=(),
        )

    try:
        grants = read_permission_grants(
            db_path,
            caller_plugin_id=normalized_caller_plugin_id,
            capability_name=normalized_capability_name,
            limit=normalized_limit,
        )
    except PermissionGrantReadError as exc:
        return PermissionGrantListResult(
            app_home=app_home,
            database_error=str(exc),
            caller_plugin_id=normalized_caller_plugin_id,
            capability_name=normalized_capability_name,
            limit=normalized_limit,
            returned_count=0,
            grants=(),
        )

    grant_results = tuple(permission_grant_result(grant) for grant in grants)
    return PermissionGrantListResult(
        app_home=app_home,
        database_error=None,
        caller_plugin_id=normalized_caller_plugin_id,
        capability_name=normalized_capability_name,
        limit=normalized_limit,
        returned_count=len(grant_results),
        grants=grant_results,
    )


def validate_optional_filter(field_name: str, value: str | None) -> str | None:
    if value is None:
        return None
    require_non_empty(field_name, value)
    return value


def validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PermissionValidationError("limit must be an integer.")
    if value < 1:
        raise PermissionValidationError("limit must be positive.")
    if value > MAX_PERMISSION_GRANT_LIMIT:
        raise PermissionValidationError(f"limit must not exceed {MAX_PERMISSION_GRANT_LIMIT}.")
    return value


def permission_grant_result(grant: PermissionGrantRecord) -> PermissionGrantResult:
    return PermissionGrantResult(
        caller_plugin_id=grant.caller_plugin_id,
        capability_name=grant.capability_name,
        risk_class=grant.risk_class.value,
        granted_by=grant.granted_by,
        granted_at=grant.granted_at,
        status=grant.status.value,
        revoked_by=grant.revoked_by,
        revoked_at=grant.revoked_at,
    )
