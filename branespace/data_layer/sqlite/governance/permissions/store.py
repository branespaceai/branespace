from __future__ import annotations

import sqlite3
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.governance.permissions.current import (
    get_current_grant,
    list_current_grants,
    read_audit_after,
)
from branespace.kernel.domain.governance.permissions import (
    PermissionGrant,
    PermissionGrantRecord,
    PermissionGrantStatus,
    PermissionValidationError,
    RiskClass,
    require_non_empty,
)
from branespace.kernel.ports.governance.permissions import (
    PermissionGrantReadError as CanonicalPermissionGrantReadError,
)

PERMISSION_GRANTS_TABLE = "permission_grants"


class PermissionGrantReadError(RuntimeError):
    """Raised when persisted permission grants cannot be read safely."""


PERMISSION_GRANT_READ_FAILED_REASON = "permission_grants registry could not be read."
PERMISSION_GRANT_INVALID_REASON = "permission grant registry contains invalid data."


class SQLitePermissionGrantStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions=None) -> None:
        self._connection = connection
        self._transactions = transactions

    def grant(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        granted_by: str | None,
    ) -> PermissionGrantRecord:
        grant = PermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )
        if granted_by is not None:
            require_non_empty("granted_by", granted_by)
        self._connection.execute(
            """
            INSERT INTO permission_grants (
                caller_plugin_id,
                capability_name,
                risk_class,
                granted_by,
                status,
                revoked_by,
                revoked_at
            )
            VALUES (?, ?, ?, ?, 'active', NULL, NULL)
            ON CONFLICT(caller_plugin_id, capability_name, risk_class)
            DO UPDATE SET
                granted_by = excluded.granted_by,
                granted_at = CASE
                    WHEN strftime('%Y-%m-%dT%H:%M:%fZ', 'now') = permission_grants.granted_at
                    THEN strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '+0.001 seconds')
                    ELSE strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                END,
                status = 'active',
                revoked_by = NULL,
                revoked_at = NULL
            WHERE permission_grants.status = 'revoked'
            """,
            (
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
                granted_by,
            ),
        )
        record = self._get_projection(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
        )
        if record is None:
            raise PermissionValidationError(
                f"permission grant was not persisted: {grant.caller_plugin_id} "
                f"{grant.capability_name} {grant.risk_class.value}."
            )
        return record

    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        revoked_by: str | None,
    ) -> PermissionGrantRecord:
        grant = PermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )
        if revoked_by is not None:
            require_non_empty("revoked_by", revoked_by)
        self._connection.execute(
            """
            UPDATE permission_grants
            SET
                status = 'revoked',
                revoked_by = ?,
                revoked_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE caller_plugin_id = ?
                AND capability_name = ?
                AND risk_class = ?
                AND status = 'active'
            """,
            (
                revoked_by,
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
            ),
        )
        record = self._get_projection(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
        )
        if record is None:
            raise PermissionValidationError(
                f"permission grant was not revoked: {grant.caller_plugin_id} "
                f"{grant.capability_name} {grant.risk_class.value}."
            )
        return record

    def get(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
    ) -> PermissionGrantRecord | None:
        return get_current_grant(
            self,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )

    def _get_projection(
        self, *, caller_plugin_id: str, capability_name: str, risk_class: RiskClass
    ) -> PermissionGrantRecord | None:
        grant = PermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )
        row = self._connection.execute(
            """
            SELECT
                caller_plugin_id,
                capability_name,
                risk_class,
                granted_by,
                granted_at,
                status,
                revoked_by,
                revoked_at
            FROM permission_grants
            WHERE caller_plugin_id = ?
                AND capability_name = ?
                AND risk_class = ?
            """,
            (grant.caller_plugin_id, grant.capability_name, grant.risk_class.value),
        ).fetchone()
        return None if row is None else record_from_row(row)

    def list_grants(self) -> tuple[PermissionGrantRecord, ...]:
        return list_current_grants(self)

    def list_active_grants(self) -> tuple[PermissionGrantRecord, ...]:
        return list_current_grants(self, status=PermissionGrantStatus.ACTIVE)

    def list_filtered_grants(
        self, *, caller_plugin_id=None, capability_name=None, status=None, limit=100
    ):
        if limit is None:
            raise ValueError("limit must be an integer between 1 and 100.")
        return list_current_grants(
            self,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            status=status,
            limit=limit,
        )

    def read_audit_after(self, *, after_sequence, limit):
        return read_audit_after(self, after_sequence=after_sequence, limit=limit)


def read_permission_grants(
    database_path: Path,
    *,
    caller_plugin_id: str | None = None,
    capability_name: str | None = None,
    status: PermissionGrantStatus | None = None,
    limit: int | None = None,
) -> tuple[PermissionGrantRecord, ...]:
    try:
        normalized_caller_plugin_id = validate_optional_filter(
            "caller_plugin_id",
            caller_plugin_id,
        )
        normalized_capability_name = validate_optional_filter(
            "capability_name",
            capability_name,
        )
        normalized_status = validate_optional_status(status)
        normalized_limit = validate_optional_limit(limit)
        connection = connect_readonly_database(database_path)
        try:
            return query_permission_grants(
                connection,
                caller_plugin_id=normalized_caller_plugin_id,
                capability_name=normalized_capability_name,
                status=normalized_status,
                limit=normalized_limit,
            )
        finally:
            connection.close()
    except CanonicalPermissionGrantReadError:
        raise PermissionGrantReadError(PERMISSION_GRANT_INVALID_REASON) from None
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise PermissionGrantReadError(PERMISSION_GRANT_READ_FAILED_REASON) from exc
    except (ValueError, PermissionValidationError) as exc:
        raise PermissionGrantReadError(PERMISSION_GRANT_INVALID_REASON) from exc


def query_permission_grants(
    connection: sqlite3.Connection,
    *,
    caller_plugin_id: str | None,
    capability_name: str | None,
    status: PermissionGrantStatus | None,
    limit: int | None,
) -> tuple[PermissionGrantRecord, ...]:
    return list_current_grants(
        SQLitePermissionGrantStore(connection),
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        status=status,
        limit=limit,
    )


def record_from_row(row: sqlite3.Row) -> PermissionGrantRecord:
    return PermissionGrantRecord(
        caller_plugin_id=row["caller_plugin_id"],
        capability_name=row["capability_name"],
        risk_class=RiskClass(row["risk_class"]),
        granted_by=row["granted_by"],
        granted_at=row["granted_at"],
        status=PermissionGrantStatus(row["status"]),
        revoked_by=row["revoked_by"],
        revoked_at=row["revoked_at"],
    )


def validate_optional_filter(field_name: str, value: str | None) -> str | None:
    if value is None:
        return None
    require_non_empty(field_name, value)
    return value


def validate_optional_limit(value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise PermissionValidationError("limit must be an integer.")
    if value < 1:
        raise PermissionValidationError("limit must be positive.")
    return value


def validate_optional_status(
    value: PermissionGrantStatus | None,
) -> PermissionGrantStatus | None:
    if value is None:
        return None
    if not isinstance(value, PermissionGrantStatus):
        raise PermissionValidationError("permission grant status must be supported.")
    return value
