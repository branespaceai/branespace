from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    native_readers_match,
)
from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
    encode_canonical_json,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionDefaultRecord,
    ConnectionRecord,
    ConnectionStatus,
    ConnectionValidationError,
    parse_connection_created_payload,
    parse_connection_updated_payload,
    validate_connection_id,
    validate_connection_settings,
    validate_connection_type_digest,
    validate_connection_type_id,
    validate_secret_ref_map,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    validate_json_object,
)


class ConnectionReadError(RuntimeError):
    """Raised when persisted connection records cannot be read safely."""


CONNECTION_READ_FAILED_REASON = "connection registry could not be read."
CONNECTION_INVALID_REASON = "connection registry contains invalid data."


_EVENT_FIELDS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_LATEST_EVENT = """SELECT * FROM events
               WHERE source = ? AND event_type IN (?, ?, ?, ?)
                 AND json_extract(payload_json, '$.connection_id') = ?
               ORDER BY sequence DESC LIMIT 1"""


class SQLiteConnectionStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions=None) -> None:
        self._connection = connection
        self._transactions = transactions

    def get_active_with_event_revision(self, connection_id):
        connection_id = validate_connection_id(connection_id)

        def read():
            return self._read_active_with_event_revision(connection_id)

        if not native_readers_match((self,), _CONNECTION_READERS, self._connection):
            return read()
        return read_observed_record(
            self,
            participant="connections",
            key=("active_revision", connection_id),
            read=read,
        )

    def _read_active_with_event_revision(self, connection_id: str) -> tuple[ConnectionRecord, int]:
        """Read one active projection against its latest canonical lifecycle fact.

        The event sequence fences updates even when SQLite timestamps coincide.
        This does not change the existing connection-binding digest protocol.
        """
        with (
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions)
        ):
            return self._active_with_event_revision(connection_id)

    def _active_with_event_revision(self, connection_id: str) -> tuple[ConnectionRecord, int]:
        connection_id = validate_connection_id(connection_id)
        native = (
            type(self) is SQLiteConnectionStore
            and getattr(self.get, "__func__", None) is _ORIGINAL_GET
        )
        record = None if native else self.get(connection_id)
        statement = _LATEST_EVENT
        parameters = (
            CONNECTION_EVENT_SOURCE,
            CONNECTION_CREATED_EVENT_TYPE,
            CONNECTION_UPDATED_EVENT_TYPE,
            CONNECTION_DISABLED_EVENT_TYPE,
            CONNECTION_DELETED_EVENT_TYPE,
            connection_id,
        )
        if native:
            # Acquire the projection and canonical lifecycle fact in one snapshot row.
            statement = (
                "SELECT c.*, "
                + ", ".join(f"e.{name} AS fact_{name}" for name in _EVENT_FIELDS)
                + " FROM connections c LEFT JOIN ("
                + statement
                + ") e ON 1=1"
                + " WHERE c.connection_id = ?"
            )
            parameters = (*parameters, connection_id)
        row = self._connection.execute(statement, parameters).fetchone()
        if native:
            record = (
                None
                if row is None
                else record_from_row(
                    {key: value for key, value in dict(row).items() if not key.startswith("fact_")}
                )
            )
            row = (
                None
                if row is None or row["fact_sequence"] is None
                else {name: row["fact_" + name] for name in _EVENT_FIELDS}
            )
        return _active_record(record, row)

    def create(
        self,
        *,
        connection_id: str,
        display_name: str,
        connection_type_id: str,
        declaring_plugin_id: str,
        connection_type_digest: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
    ) -> ConnectionRecord:
        normalized = _normalize_snapshot(
            connection_id=connection_id,
            display_name=display_name,
            connection_type_id=connection_type_id,
            declaring_plugin_id=declaring_plugin_id,
            connection_type_digest=connection_type_digest,
            settings=settings,
            secret_refs=secret_refs,
        )
        self._connection.execute(
            """
            INSERT INTO connections (
                connection_id,
                display_name,
                connection_type_id,
                declaring_plugin_id,
                connection_type_digest,
                status,
                settings_json,
                secret_refs_json,
                created_at,
                updated_at,
                disabled_at,
                deleted_at
            )
            VALUES (
                ?, ?, ?, ?, ?, 'active', ?, ?,
                strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                NULL,
                NULL
            )
            """,
            (
                normalized.connection_id,
                normalized.display_name,
                normalized.connection_type_id,
                normalized.declaring_plugin_id,
                normalized.connection_type_digest,
                normalized.settings_json,
                normalized.secret_refs_json,
            ),
        )
        return self._record_by_connection_id(normalized.connection_id)

    def update(
        self,
        *,
        connection_id: str,
        display_name: str,
        connection_type_id: str,
        declaring_plugin_id: str,
        connection_type_digest: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
    ) -> ConnectionRecord:
        normalized = _normalize_snapshot(
            connection_id=connection_id,
            display_name=display_name,
            connection_type_id=connection_type_id,
            declaring_plugin_id=declaring_plugin_id,
            connection_type_digest=connection_type_digest,
            settings=settings,
            secret_refs=secret_refs,
        )
        current = self._record_by_connection_id(normalized.connection_id)
        if current.status is ConnectionStatus.DELETED:
            raise ConnectionValidationError("deleted connections cannot be updated.")
        self._connection.execute(
            """
            UPDATE connections
            SET
                display_name = ?,
                connection_type_id = ?,
                declaring_plugin_id = ?,
                connection_type_digest = ?,
                settings_json = ?,
                secret_refs_json = ?,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE connection_id = ?
            """,
            (
                normalized.display_name,
                normalized.connection_type_id,
                normalized.declaring_plugin_id,
                normalized.connection_type_digest,
                normalized.settings_json,
                normalized.secret_refs_json,
                normalized.connection_id,
            ),
        )
        return self._record_by_connection_id(normalized.connection_id)

    def mark_disabled(self, *, connection_id: str) -> ConnectionRecord:
        normalized_connection_id = validate_connection_id(connection_id)
        current = self._record_by_connection_id(normalized_connection_id)
        if current.status is ConnectionStatus.DELETED:
            raise ConnectionValidationError("deleted connections cannot be disabled.")
        self._connection.execute(
            """
            UPDATE connections
            SET
                status = 'disabled',
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                disabled_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                deleted_at = NULL
            WHERE connection_id = ?
            """,
            (normalized_connection_id,),
        )
        return self._record_by_connection_id(normalized_connection_id)

    def mark_deleted(self, *, connection_id: str) -> ConnectionRecord:
        normalized_connection_id = validate_connection_id(connection_id)
        self._connection.execute(
            """
            UPDATE connections
            SET
                status = 'deleted',
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                deleted_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE connection_id = ?
            """,
            (normalized_connection_id,),
        )
        return self._record_by_connection_id(normalized_connection_id)

    def get(self, connection_id: str) -> ConnectionRecord | None:
        row = self._connection.execute(
            """
            SELECT
                connection_id,
                display_name,
                connection_type_id,
                declaring_plugin_id,
                connection_type_digest,
                status,
                settings_json,
                secret_refs_json,
                created_at,
                updated_at,
                disabled_at,
                deleted_at
            FROM connections
            WHERE connection_id = ?
            """,
            (connection_id,),
        ).fetchone()
        return None if row is None else record_from_row(row)

    def list_records(self) -> tuple[ConnectionRecord, ...]:
        rows = self._connection.execute(
            """
            SELECT
                connection_id,
                display_name,
                connection_type_id,
                declaring_plugin_id,
                connection_type_digest,
                status,
                settings_json,
                secret_refs_json,
                created_at,
                updated_at,
                disabled_at,
                deleted_at
            FROM connections
            ORDER BY connection_type_id, display_name, connection_id
            """
        ).fetchall()
        return tuple(record_from_row(row) for row in rows)

    def set_global_default(
        self,
        *,
        connection_type_id: str,
        connection_id: str,
    ) -> ConnectionDefaultRecord:
        normalized_connection_type_id = validate_connection_type_id(connection_type_id)
        normalized_connection_id = validate_connection_id(connection_id)
        record = self.get(normalized_connection_id)
        if record is None:
            raise ConnectionValidationError(f"connection not found: {normalized_connection_id}.")
        if record.status is not ConnectionStatus.ACTIVE:
            raise ConnectionValidationError("default connection must be active.")
        if record.connection_type_id != normalized_connection_type_id:
            raise ConnectionValidationError("default connection type does not match.")

        self._connection.execute(
            """
            INSERT INTO connection_defaults (connection_type_id, connection_id, set_at)
            VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            ON CONFLICT(connection_type_id) DO UPDATE SET
                connection_id = excluded.connection_id,
                set_at = excluded.set_at
            """,
            (normalized_connection_type_id, normalized_connection_id),
        )
        default = self.get_global_default(normalized_connection_type_id)
        if default is None:
            raise ConnectionValidationError("connection default was not persisted.")
        return default

    def get_global_default(self, connection_type_id: str) -> ConnectionDefaultRecord | None:
        normalized_connection_type_id = validate_connection_type_id(connection_type_id)
        row = self._connection.execute(
            """
            SELECT connection_type_id, connection_id, set_at
            FROM connection_defaults
            WHERE connection_type_id = ?
            """,
            (normalized_connection_type_id,),
        ).fetchone()
        return None if row is None else default_from_row(row)

    def _record_by_connection_id(self, connection_id: str) -> ConnectionRecord:
        record = self.get(connection_id)
        if record is None:
            raise ConnectionValidationError(f"connection not found: {connection_id}.")
        return record


def read_connection_records(path: Path) -> tuple[ConnectionRecord, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLiteConnectionStore(connection).list_records()
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise ConnectionReadError(CONNECTION_READ_FAILED_REASON) from exc
    except (ConnectionValidationError, JsonCodecError) as exc:
        raise ConnectionReadError(CONNECTION_INVALID_REASON) from exc


def record_from_row(row: sqlite3.Row) -> ConnectionRecord:
    try:
        settings = decode_json_object(row["settings_json"])
        secret_refs = decode_secret_ref_map(row["secret_refs_json"])
        return ConnectionRecord(
            connection_id=row["connection_id"],
            display_name=row["display_name"],
            connection_type_id=row["connection_type_id"],
            declaring_plugin_id=row["declaring_plugin_id"],
            connection_type_digest=row["connection_type_digest"],
            status=ConnectionStatus(row["status"]),
            settings=settings,
            secret_refs=secret_refs,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            disabled_at=row["disabled_at"],
            deleted_at=row["deleted_at"],
        )
    except (ValueError, TypeError, JsonCodecError, JsonValueValidationError) as exc:
        raise ConnectionValidationError("persisted connection row is malformed.") from exc


def default_from_row(row: sqlite3.Row) -> ConnectionDefaultRecord:
    return ConnectionDefaultRecord(
        connection_type_id=row["connection_type_id"],
        connection_id=row["connection_id"],
        set_at=row["set_at"],
    )


def decode_json_object(value_json: str) -> Mapping[str, Any]:
    value = decode_json(value_json)
    validate_json_object(value)
    return validate_connection_settings(value)


def decode_secret_ref_map(value_json: str) -> Mapping[str, str]:
    value = decode_json(value_json)
    return validate_secret_ref_map(value)


class _NormalizedSnapshot:
    def __init__(
        self,
        *,
        connection_id: str,
        display_name: str,
        connection_type_id: str,
        declaring_plugin_id: str,
        connection_type_digest: str,
        settings_json: str,
        secret_refs_json: str,
    ) -> None:
        self.connection_id = connection_id
        self.display_name = display_name
        self.connection_type_id = connection_type_id
        self.declaring_plugin_id = declaring_plugin_id
        self.connection_type_digest = connection_type_digest
        self.settings_json = settings_json
        self.secret_refs_json = secret_refs_json


def _normalize_snapshot(
    *,
    connection_id: str,
    display_name: str,
    connection_type_id: str,
    declaring_plugin_id: str,
    connection_type_digest: str,
    settings: Mapping[str, Any],
    secret_refs: Mapping[str, str],
) -> _NormalizedSnapshot:
    record = ConnectionRecord(
        connection_id=connection_id,
        display_name=display_name,
        connection_type_id=connection_type_id,
        declaring_plugin_id=declaring_plugin_id,
        connection_type_digest=connection_type_digest,
        status=ConnectionStatus.ACTIVE,
        settings=settings,
        secret_refs=secret_refs,
        created_at="1970-01-01T00:00:00.000Z",
        updated_at="1970-01-01T00:00:00.000Z",
    )
    try:
        settings_json = encode_canonical_json(record.settings)
        secret_refs_json = encode_canonical_json(record.secret_refs)
    except JsonCodecError as exc:
        raise ConnectionValidationError("connection snapshot must be JSON-serializable.") from exc

    return _NormalizedSnapshot(
        connection_id=record.connection_id,
        display_name=record.display_name,
        connection_type_id=record.connection_type_id,
        declaring_plugin_id=record.declaring_plugin_id,
        connection_type_digest=validate_connection_type_digest(record.connection_type_digest),
        settings_json=settings_json,
        secret_refs_json=secret_refs_json,
    )


_ORIGINAL_GET = SQLiteConnectionStore.get


def _active_record(record, row):
    """Validate detached projection/lifecycle rows with the ordinary getter rules."""
    if record is None or record.status is not ConnectionStatus.ACTIVE or row is None:
        raise ConnectionValidationError("active connection event is unavailable.")
    event = event_from_row(row)
    if event.event_type == CONNECTION_CREATED_EVENT_TYPE:
        payload = parse_connection_created_payload(event.payload)
    elif event.event_type == CONNECTION_UPDATED_EVENT_TYPE:
        payload = parse_connection_updated_payload(event.payload)
    else:
        raise ConnectionValidationError("active connection event is unavailable.")
    if event.sequence >= 2**63 or any(
        getattr(record, name) != payload[name]
        for name in (
            "connection_id",
            "display_name",
            "connection_type_id",
            "declaring_plugin_id",
            "connection_type_digest",
            "settings",
            "secret_refs",
        )
    ):
        raise ConnectionValidationError("connection projection does not match its current event.")
    return record, event.sequence


_CONNECTION_READERS = graph_reader_implementations(SQLiteConnectionStore)
