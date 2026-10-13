from __future__ import annotations

import sqlite3
from contextlib import closing, nullcontext
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginLifecycleValidationError,
    validate_durable_plugin_lifecycle_state,
    validate_lifecycle_identifier,
    validate_lifecycle_string,
    validate_lifecycle_version,
)

PLUGIN_LIFECYCLE_TABLE = "plugin_lifecycle"


class PluginLifecycleReadError(RuntimeError):
    """Raised when persisted plugin lifecycle records cannot be read safely."""


PLUGIN_LIFECYCLE_READ_FAILED_REASON = "plugin lifecycle registry could not be read."
PLUGIN_LIFECYCLE_INVALID_REASON = "plugin lifecycle registry contains invalid data."


class SQLitePluginLifecycleStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def install(
        self,
        *,
        plugin_id: str,
        name: str,
        version: str,
        source_root: str,
        manifest_path: str,
    ) -> PluginLifecycleRecord:
        normalized_plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
        normalized_name = validate_lifecycle_string("name", name)
        normalized_version = validate_lifecycle_version(version)
        normalized_source_root = validate_lifecycle_string("source_root", source_root)
        normalized_manifest_path = validate_lifecycle_string("manifest_path", manifest_path)
        self._connection.execute(
            """
            INSERT INTO plugin_lifecycle (
                plugin_id,
                name,
                version,
                state,
                source_root,
                manifest_path
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                normalized_plugin_id,
                normalized_name,
                normalized_version,
                PluginLifecycleState.INSTALLED.value,
                normalized_source_root,
                normalized_manifest_path,
            ),
        )
        return self._record_by_plugin_id(normalized_plugin_id)

    def get(self, plugin_id: str) -> PluginLifecycleRecord | None:
        row = self._connection.execute(
            """
            SELECT
                plugin_id,
                name,
                version,
                state,
                source_root,
                manifest_path,
                installed_at,
                updated_at
            FROM plugin_lifecycle
            WHERE plugin_id = ?
            """,
            (plugin_id,),
        ).fetchone()
        return None if row is None else record_from_row(row)

    def replace_release(
        self,
        *,
        plugin_id: str,
        name: str,
        version: str,
        source_root: str,
        manifest_path: str,
    ) -> PluginLifecycleRecord:
        normalized_plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
        normalized_name = validate_lifecycle_string("name", name)
        normalized_version = validate_lifecycle_version(version)
        normalized_source_root = validate_lifecycle_string("source_root", source_root)
        normalized_manifest_path = validate_lifecycle_string("manifest_path", manifest_path)
        cursor = self._connection.execute(
            """
            UPDATE plugin_lifecycle
            SET
                name = ?,
                version = ?,
                state = ?,
                source_root = ?,
                manifest_path = ?,
                updated_at = max(
                    strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                    strftime(
                        '%Y-%m-%dT%H:%M:%fZ',
                        updated_at,
                        '+0.001 seconds'
                    )
                )
            WHERE plugin_id = ?
            """,
            (
                normalized_name,
                normalized_version,
                PluginLifecycleState.INSTALLED.value,
                normalized_source_root,
                normalized_manifest_path,
                normalized_plugin_id,
            ),
        )
        if cursor.rowcount != 1:
            raise PluginLifecycleValidationError(
                f"plugin is not installed: {normalized_plugin_id}."
            )
        return self._record_by_plugin_id(normalized_plugin_id)

    def update_state(
        self,
        *,
        plugin_id: str,
        state: PluginLifecycleState,
    ) -> PluginLifecycleRecord:
        normalized_plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
        normalized_state = validate_durable_plugin_lifecycle_state(state)
        self._connection.execute(
            """
            UPDATE plugin_lifecycle
            SET state = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE plugin_id = ?
            """,
            (normalized_state.value, normalized_plugin_id),
        )
        return self._record_by_plugin_id(normalized_plugin_id)

    def list_records(self, *, limit: int | None = None) -> tuple[PluginLifecycleRecord, ...]:
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 10001):
            raise ValueError("lifecycle inventory limit is invalid.")
        rows = self._connection.execute(
            """
            SELECT
                plugin_id,
                name,
                version,
                state,
                source_root,
                manifest_path,
                installed_at,
                updated_at
            FROM plugin_lifecycle
            ORDER BY plugin_id
            """
            + (" LIMIT ?" if limit is not None else ""),
            () if limit is None else (limit,),
        ).fetchall()
        return tuple(record_from_row(row) for row in rows)

    def _record_by_plugin_id(self, plugin_id: str) -> PluginLifecycleRecord:
        record = self.get(plugin_id)
        if record is None:
            raise PluginLifecycleValidationError(f"plugin is not installed: {plugin_id}.")
        return record


def read_plugin_lifecycle_records(
    database_path: Path, *, connection: sqlite3.Connection | None = None
) -> tuple[PluginLifecycleRecord, ...]:
    """Join a caller's snapshot when supplied; never close its connection."""
    try:
        with (
            closing(connect_readonly_database(database_path))
            if connection is None
            else nullcontext(connection)
        ) as current:
            return SQLitePluginLifecycleStore(current).list_records()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise PluginLifecycleReadError(PLUGIN_LIFECYCLE_READ_FAILED_REASON) from exc
    except (ValueError, PluginLifecycleValidationError) as exc:
        raise PluginLifecycleReadError(PLUGIN_LIFECYCLE_INVALID_REASON) from exc


def record_from_row(row: sqlite3.Row) -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=row["plugin_id"],
        name=row["name"],
        version=row["version"],
        state=PluginLifecycleState(row["state"]),
        source_root=row["source_root"],
        manifest_path=row["manifest_path"],
        installed_at=row["installed_at"],
        updated_at=row["updated_at"],
    )
