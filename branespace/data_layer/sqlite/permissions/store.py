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


def read_permission_grants(database_path: Path) -> tuple[PermissionGrantRecord, ...]:
    try:
        database_file = database_path.expanduser().resolve()
        connection = sqlite3.connect(
            f"file:{database_file}?mode=ro",
            uri=True,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        try:
            return SQLitePermissionGrantStore(connection).list_grants()
        finally:
            connection.close()
    except (OSError, sqlite3.Error, ValueError, PermissionValidationError) as exc:
        raise PermissionGrantReadError(str(exc)) from exc


def record_from_row(row: sqlite3.Row) -> PermissionGrantRecord:
    return PermissionGrantRecord(
        caller_plugin_id=row["caller_plugin_id"],
        capability_name=row["capability_name"],
        risk_class=RiskClass(row["risk_class"]),
        granted_by=row["granted_by"],
        granted_at=row["granted_at"],
    )
