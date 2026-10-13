"""Plugin lifecycle projection on the selected PostgreSQL transaction."""

from __future__ import annotations

from psycopg import Connection

from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginLifecycleValidationError,
    validate_durable_plugin_lifecycle_state,
    validate_lifecycle_identifier,
    validate_lifecycle_string,
    validate_lifecycle_version,
)


class PostgreSQLPluginLifecycleStore:
    def __init__(self, connection: Connection, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def install(
        self,
        *,
        plugin_id: str,
        name: str,
        version: str,
        source_root: str,
        manifest_path: str,
    ) -> PluginLifecycleRecord:
        self._transactions.require_writable(self._connection)
        values = _release_values(plugin_id, name, version, source_root, manifest_path)
        row = self._connection.execute(
            """
            INSERT INTO plugin_lifecycle (
                plugin_id, name, version, source_root, manifest_path, state
            ) VALUES (%s, %s, %s, %s, %s, 'installed') RETURNING *
            """,
            values,
        ).fetchone()
        return _record(row)

    def get(self, plugin_id: str) -> PluginLifecycleRecord | None:
        row = self._connection.execute(
            "SELECT * FROM plugin_lifecycle WHERE plugin_id = %s", (plugin_id,)
        ).fetchone()
        return None if row is None else _record(row)

    def replace_release(
        self,
        *,
        plugin_id: str,
        name: str,
        version: str,
        source_root: str,
        manifest_path: str,
    ) -> PluginLifecycleRecord:
        self._transactions.require_writable(self._connection)
        plugin_id, name, version, source_root, manifest_path = _release_values(
            plugin_id, name, version, source_root, manifest_path
        )
        row = self._connection.execute(
            """
            UPDATE plugin_lifecycle
            SET name = %s, version = %s, state = 'installed',
                source_root = %s, manifest_path = %s,
                updated_at = to_char(
                    GREATEST(clock_timestamp(), updated_at::timestamptz + interval '1 millisecond')
                    AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'
                )
            WHERE plugin_id = %s RETURNING *
            """,
            (name, version, source_root, manifest_path, plugin_id),
        ).fetchone()
        return _required_record(row, plugin_id)

    def update_state(self, *, plugin_id: str, state: PluginLifecycleState) -> PluginLifecycleRecord:
        self._transactions.require_writable(self._connection)
        plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
        state = validate_durable_plugin_lifecycle_state(state)
        row = self._connection.execute(
            """
            UPDATE plugin_lifecycle
            SET state = %s, updated_at = to_char(
                clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'
            )
            WHERE plugin_id = %s RETURNING *
            """,
            (state.value, plugin_id),
        ).fetchone()
        return _required_record(row, plugin_id)

    def list_records(self, *, limit: int | None = None) -> tuple[PluginLifecycleRecord, ...]:
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 10001):
            raise ValueError("lifecycle inventory limit is invalid.")
        rows = self._connection.execute(
            'SELECT * FROM plugin_lifecycle ORDER BY plugin_id COLLATE "C"'
            + (" LIMIT %s" if limit is not None else ""),
            () if limit is None else (limit,),
        ).fetchall()
        return tuple(_record(row) for row in rows)


def _release_values(plugin_id, name, version, source_root, manifest_path):
    return (
        validate_lifecycle_identifier("plugin_id", plugin_id),
        validate_lifecycle_string("name", name),
        validate_lifecycle_version(version),
        validate_lifecycle_string("source_root", source_root),
        validate_lifecycle_string("manifest_path", manifest_path),
    )


def _required_record(row, plugin_id: str) -> PluginLifecycleRecord:
    if row is None:
        raise PluginLifecycleValidationError(f"plugin is not installed: {plugin_id}.")
    return _record(row)


def _record(row) -> PluginLifecycleRecord:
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
