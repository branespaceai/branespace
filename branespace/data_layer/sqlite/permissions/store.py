from __future__ import annotations

import sqlite3
from pathlib import Path

from branespace.kernel.domain.permissions import (
    PermissionGrant,
    PermissionGrantRecord,
    PermissionValidationError,
    RiskClass,
    require_non_empty,
)

PERMISSION_GRANTS_TABLE = "permission_grants"


class PermissionGrantReadError(RuntimeError):
    """Raised when persisted permission grants cannot be read safely."""


class SQLitePermissionGrantStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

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
                granted_by
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
                granted_by,
            ),
        )
        record = self.get(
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

    def get(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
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
                granted_at
            FROM permission_grants
            WHERE caller_plugin_id = ?
                AND capability_name = ?
                AND risk_class = ?
            """,
            (grant.caller_plugin_id, grant.capability_name, grant.risk_class.value),
        ).fetchone()
        return None if row is None else record_from_row(row)

    def list_grants(self) -> tuple[PermissionGrantRecord, ...]:
        rows = self._connection.execute(
            """
            SELECT
                caller_plugin_id,
                capability_name,
                risk_class,
                granted_by,
                granted_at
            FROM permission_grants
            ORDER BY caller_plugin_id, capability_name, risk_class
            """
        ).fetchall()
        return tuple(record_from_row(row) for row in rows)


def read_permission_grants(
    database_path: Path,
    *,
    caller_plugin_id: str | None = None,
    capability_name: str | None = None,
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
        normalized_limit = validate_optional_limit(limit)
        database_file = database_path.expanduser().resolve()
        connection = sqlite3.connect(
            f"file:{database_file}?mode=ro",
            uri=True,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        try:
            return query_permission_grants(
                connection,
                caller_plugin_id=normalized_caller_plugin_id,
                capability_name=normalized_capability_name,
                limit=normalized_limit,
            )
        finally:
            connection.close()
    except (OSError, sqlite3.Error, ValueError, PermissionValidationError) as exc:
        raise PermissionGrantReadError(str(exc)) from exc


def query_permission_grants(
    connection: sqlite3.Connection,
    *,
    caller_plugin_id: str | None,
    capability_name: str | None,
    limit: int | None,
) -> tuple[PermissionGrantRecord, ...]:
    clauses: list[str] = []
    parameters: list[str | int] = []
    if caller_plugin_id is not None:
        clauses.append("caller_plugin_id = ?")
        parameters.append(caller_plugin_id)
    if capability_name is not None:
        clauses.append("capability_name = ?")
        parameters.append(capability_name)

    statement = """
        SELECT
            caller_plugin_id,
            capability_name,
            risk_class,
            granted_by,
            granted_at
        FROM permission_grants
    """
    if clauses:
        statement += " WHERE " + " AND ".join(clauses)
    statement += " ORDER BY caller_plugin_id, capability_name, risk_class"
    if limit is not None:
        statement += " LIMIT ?"
        parameters.append(limit)

    rows = connection.execute(statement, tuple(parameters)).fetchall()
    return tuple(record_from_row(row) for row in rows)


def record_from_row(row: sqlite3.Row) -> PermissionGrantRecord:
    return PermissionGrantRecord(
        caller_plugin_id=row["caller_plugin_id"],
        capability_name=row["capability_name"],
        risk_class=RiskClass(row["risk_class"]),
        granted_by=row["granted_by"],
        granted_at=row["granted_at"],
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
