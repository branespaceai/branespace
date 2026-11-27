"""Plugin settings projections and activation reads on PostgreSQL."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any

from psycopg import Connection
from psycopg.pq import TransactionStatus

from branespace.data_layer.common.transactions.fact_readers import read_retained_settings
from branespace.data_layer.postgresql.extensions.plugins import PostgreSQLPluginLifecycleStore
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    PLUGIN_SETTINGS_SCOPE_TYPE,
    PluginSettingsSchemaArtifact,
    PluginSettingsSnapshot,
    PluginSettingsValidationError,
    validate_plugin_settings_plugin_id,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.extensions.plugin_settings import (
    PluginSettingsSchemaActivationResolver,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_ENVELOPE_KEYS = frozenset({"revision", "plugin_version", "manifest_digest", "settings"})
_VALIDATION_TIMESTAMP = "1970-01-01T00:00:00.000Z"
PLUGIN_SETTINGS_MAX_LIST_LIMIT = 1_000


class PluginSettingsStorageError(PluginConfigurationStorageError, ValueError):
    """A PostgreSQL plugin-settings projection or canonical history is invalid."""


class PostgreSQLPluginSettingsStore:
    def __init__(self, connection: Connection, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def get(self, *, plugin_id: str) -> PluginSettingsSnapshot | None:
        plugin_id = _validate_plugin_id(plugin_id)
        return read_retained_settings(
            self,
            plugin_id,
            read_head=lambda: self._head(plugin_id),
            read=lambda: self._read(plugin_id),
        )

    def _head(self, plugin_id):
        coordinate = (PLUGIN_SETTINGS_SCOPE_TYPE, plugin_id, PLUGIN_SETTINGS_DOCUMENT_KEY)
        with self._connection.cursor() as cursor:
            cursor.execute(
                "SELECT (SELECT revision FROM settings_fact_state "
                "WHERE scope_type=%s AND scope_id=%s AND setting_key=%s) AS revision, "
                "EXISTS(SELECT 1 FROM settings WHERE scope_type=%s AND scope_id=%s AND key=%s) AS present",
                (*coordinate, *coordinate),
            )
            row = cursor.fetchone()
        if row is None or type(row["present"]) is not bool:
            raise PluginSettingsStorageError("plugin settings dependency head is unavailable.")
        return row["revision"], row["present"]

    def _read(self, plugin_id):
        row = self._connection.execute(
            """
            SELECT scope_id, value_json, created_at, updated_at FROM settings
            WHERE scope_type = %s AND scope_id = %s AND key = %s
            """,
            (PLUGIN_SETTINGS_SCOPE_TYPE, plugin_id, PLUGIN_SETTINGS_DOCUMENT_KEY),
        ).fetchone()
        return None if row is None else _snapshot(row)

    def list(self, *, limit: int) -> tuple[PluginSettingsSnapshot, ...]:
        limit = _validate_limit(limit)
        rows = self._connection.execute(
            """
            SELECT scope_id, value_json, created_at, updated_at FROM settings
            WHERE scope_type = %s AND key = %s ORDER BY scope_id COLLATE "C" LIMIT %s
            """,
            (PLUGIN_SETTINGS_SCOPE_TYPE, PLUGIN_SETTINGS_DOCUMENT_KEY, limit),
        ).fetchall()
        return tuple(_snapshot(row) for row in rows)

    def history(self, *, plugin_id: str) -> Iterator[PluginSettingsSnapshot]:
        """Yield exact canonical revisions; projections cannot establish lineage."""
        plugin_id = _validate_plugin_id(plugin_id)
        rows = self._connection.execute(
            """
            SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
            FROM events WHERE event_type = %s
              AND (payload_json::jsonb->>'plugin_id') COLLATE "C" = %s
            ORDER BY sequence
            """,
            (PLUGIN_SETTINGS_REPLACED_EVENT_TYPE, plugin_id),
        )
        previous_revision = None
        for row in rows:
            event = Event(
                sequence=row["sequence"],
                id=row["id"],
                event_type=row["event_type"],
                actor_id=row["actor_id"],
                source=row["source"],
                payload=_decode(row["payload_json"]),
                created_at=row["created_at"],
            )
            payload = event.payload
            if (
                event.source != PLUGIN_SETTINGS_EVENT_SOURCE
                or set(payload)
                != {
                    "plugin_id",
                    "plugin_version",
                    "manifest_digest",
                    "previous_revision",
                    "settings",
                }
                or payload["plugin_id"] != plugin_id
                or payload["previous_revision"] != previous_revision
            ):
                raise PluginSettingsStorageError("plugin settings history is invalid.")
            yield PluginSettingsSnapshot(
                plugin_id=plugin_id,
                plugin_version=payload["plugin_version"],
                manifest_digest=payload["manifest_digest"],
                revision=event.id,
                settings=payload["settings"],
                created_at=event.created_at,
                updated_at=event.created_at,
            )
            previous_revision = event.id

    def upsert(
        self,
        *,
        plugin_id: str,
        plugin_version: str,
        manifest_digest: str,
        revision: str,
        settings: Mapping[str, Any],
    ) -> None:
        self._transactions.require_writable(self._connection)
        try:
            value = PluginSettingsSnapshot(
                plugin_id=plugin_id,
                plugin_version=plugin_version,
                manifest_digest=manifest_digest,
                revision=revision,
                settings=settings,
                created_at=_VALIDATION_TIMESTAMP,
                updated_at=_VALIDATION_TIMESTAMP,
            )
        except (TypeError, PluginSettingsValidationError) as exc:
            raise PluginSettingsStorageError(
                "plugin settings projection values are invalid."
            ) from exc
        envelope = {
            "revision": value.revision,
            "plugin_version": value.plugin_version,
            "manifest_digest": value.manifest_digest,
            "settings": value.settings,
        }
        value_json = json.dumps(
            to_json_compatible(envelope), allow_nan=False, separators=(",", ":"), sort_keys=True
        )
        self._connection.execute(
            """
            INSERT INTO settings (scope_type, scope_id, key, value_json)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT(scope_type, scope_id, key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = to_char(
                    clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'
                )
            """,
            (PLUGIN_SETTINGS_SCOPE_TYPE, value.plugin_id, PLUGIN_SETTINGS_DOCUMENT_KEY, value_json),
        )


class PostgreSQLPluginSettingsSchemaCurrentReader:
    """Resolve activation facts only inside a coherent same-connection transaction."""

    def __init__(
        self,
        *,
        connection: Connection,
        transactions: PostgreSQLUnitOfWork,
        resolver: PluginSettingsSchemaActivationResolver,
    ) -> None:
        self._connection = connection
        self._transactions = transactions
        self._resolver = resolver

    def __call__(self) -> PluginSettingsSchemaArtifact | None:
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            return None
        try:
            try:
                self._transactions.require_writable(self._connection)
            except TransactionScopeError:
                # Ordinary READ COMMITTED reads can observe a changed release
                # between the lifecycle and event queries. Explicit snapshots
                # are the other supported path besides a serialized write UOW.
                row = self._connection.execute(
                    "SELECT current_setting('transaction_isolation') AS isolation"
                ).fetchone()
                if row["isolation"] not in ("repeatable read", "serializable"):
                    return None
            facts = PostgreSQLPluginLifecycleStore(
                self._connection, self._transactions
            ).current_activation_facts()
            return self._resolver(
                lifecycle_records=tuple(item.lifecycle for item in facts),
                activation_events=tuple(
                    item.activation_event for item in facts if item.activation_event is not None
                ),
            )
        except Exception:
            return None


def _decode(value: str) -> Any:
    try:
        return to_json_compatible(
            json.loads(value, object_pairs_hook=json_object_without_duplicate_keys)
        )
    except (TypeError, ValueError, RecursionError) as exc:
        raise PluginSettingsStorageError(
            "plugin settings projection must contain valid JSON."
        ) from exc


def _snapshot(row) -> PluginSettingsSnapshot:
    envelope = _decode(row["value_json"])
    if not isinstance(envelope, dict) or frozenset(envelope) != _ENVELOPE_KEYS:
        raise PluginSettingsStorageError("plugin settings projection envelope is invalid.")
    try:
        return PluginSettingsSnapshot(
            plugin_id=row["scope_id"],
            plugin_version=envelope["plugin_version"],
            manifest_digest=envelope["manifest_digest"],
            revision=envelope["revision"],
            settings=envelope["settings"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
    except (KeyError, TypeError, PluginSettingsValidationError) as exc:
        raise PluginSettingsStorageError("plugin settings projection envelope is invalid.") from exc


def _validate_plugin_id(value: str) -> str:
    try:
        return validate_plugin_settings_plugin_id(value)
    except PluginSettingsValidationError as exc:
        raise PluginSettingsStorageError("plugin_id is invalid.") from exc


def _validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PluginSettingsStorageError("limit must be an integer.")
    if value < 1 or value > PLUGIN_SETTINGS_MAX_LIST_LIMIT:
        raise PluginSettingsStorageError(
            f"limit must be between 1 and {PLUGIN_SETTINGS_MAX_LIST_LIMIT}."
        )
    return value
