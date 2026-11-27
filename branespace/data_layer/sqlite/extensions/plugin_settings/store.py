from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
    encode_canonical_json,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    PLUGIN_SETTINGS_SCOPE_TYPE,
    PluginSettingsSnapshot,
    PluginSettingsValidationError,
    validate_plugin_settings_plugin_id,
)

_ENVELOPE_KEYS = frozenset({"revision", "plugin_version", "manifest_digest", "settings"})
_VALIDATION_TIMESTAMP = "1970-01-01T00:00:00.000Z"
PLUGIN_SETTINGS_MAX_LIST_LIMIT = 1_000
PLUGIN_SETTINGS_READ_FAILED_REASON = "plugin settings registry could not be read."
PLUGIN_SETTINGS_INVALID_REASON = "plugin settings registry contains invalid data."


class PluginSettingsStorageError(ValueError):
    """Raised when a plugin-settings projection cannot be stored or decoded."""


class PluginSettingsReadError(RuntimeError):
    """Raised when plugin-settings projections cannot be read safely."""


class SQLitePluginSettingsStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def get(self, *, plugin_id: str) -> PluginSettingsSnapshot | None:
        from branespace.data_layer.common.transactions.fact_readers import read_retained_settings

        normalized_plugin_id = _validate_plugin_id(plugin_id)
        return read_retained_settings(
            self,
            normalized_plugin_id,
            read_head=lambda: self._head(normalized_plugin_id),
            read=lambda: self._read(normalized_plugin_id),
        )

    def _head(self, plugin_id):
        row = self._connection.execute(
            "SELECT (SELECT revision FROM settings_fact_state "
            "WHERE scope_type=? AND scope_id=? AND setting_key=?) AS revision, "
            "EXISTS(SELECT 1 FROM settings WHERE scope_type=? AND scope_id=? AND key=?) "
            "AS source_present",
            (PLUGIN_SETTINGS_SCOPE_TYPE, plugin_id, PLUGIN_SETTINGS_DOCUMENT_KEY) * 2,
        ).fetchone()
        if (
            row is None
            or type(row["source_present"]) is not int
            or row["source_present"] not in (0, 1)
        ):
            raise PluginSettingsStorageError("plugin settings head is unavailable.")
        return row["revision"], bool(row["source_present"])

    def _read(self, normalized_plugin_id):
        row = self._connection.execute(
            """
            SELECT scope_id, value_json, created_at, updated_at
            FROM settings
            WHERE scope_type = ? AND scope_id = ? AND key = ?
            """,
            (
                PLUGIN_SETTINGS_SCOPE_TYPE,
                normalized_plugin_id,
                PLUGIN_SETTINGS_DOCUMENT_KEY,
            ),
        ).fetchone()
        return None if row is None else _snapshot_from_row(row)

    def list(self, *, limit: int) -> tuple[PluginSettingsSnapshot, ...]:
        normalized_limit = _validate_limit(limit)
        rows = self._connection.execute(
            """
            SELECT scope_id, value_json, created_at, updated_at
            FROM settings
            WHERE scope_type = ? AND key = ?
            ORDER BY scope_id
            LIMIT ?
            """,
            (
                PLUGIN_SETTINGS_SCOPE_TYPE,
                PLUGIN_SETTINGS_DOCUMENT_KEY,
                normalized_limit,
            ),
        ).fetchall()
        return tuple(_snapshot_from_row(row) for row in rows)

    def history(self, *, plugin_id: str) -> Iterator[PluginSettingsSnapshot]:
        """Stream canonical revisions for owner-checked legacy binding equivalence.

        This supplies historical evidence, never source selection or a grant.
        Validate the event chain; a mutable projection alone is not evidence.
        """
        plugin_id = _validate_plugin_id(plugin_id)
        rows = self._connection.execute(
            """
            SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
            FROM events WHERE event_type = ?
              AND json_extract(payload_json, '$.plugin_id') = ? ORDER BY sequence
            """,
            (PLUGIN_SETTINGS_REPLACED_EVENT_TYPE, plugin_id),
        )
        previous_revision = None
        for row in rows:
            event = event_from_row(row)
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
        validated = _validate_projection_values(
            plugin_id=plugin_id,
            plugin_version=plugin_version,
            manifest_digest=manifest_digest,
            revision=revision,
            settings=settings,
        )
        envelope = {
            "revision": validated.revision,
            "plugin_version": validated.plugin_version,
            "manifest_digest": validated.manifest_digest,
            "settings": validated.settings,
        }
        try:
            value_json = encode_canonical_json(envelope)
        except JsonCodecError as exc:
            raise PluginSettingsStorageError(
                "plugin settings projection must be JSON-serializable."
            ) from exc

        self._connection.execute(
            """
            INSERT INTO settings (scope_type, scope_id, key, value_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(scope_type, scope_id, key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """,
            (
                PLUGIN_SETTINGS_SCOPE_TYPE,
                validated.plugin_id,
                PLUGIN_SETTINGS_DOCUMENT_KEY,
                value_json,
            ),
        )


def read_plugin_settings(
    path: Path,
    *,
    plugin_id: str,
) -> PluginSettingsSnapshot | None:
    normalized_plugin_id = _validate_plugin_id(plugin_id)
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLitePluginSettingsStore(connection).get(plugin_id=normalized_plugin_id)
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise PluginSettingsReadError(PLUGIN_SETTINGS_READ_FAILED_REASON) from exc
    except (PluginSettingsStorageError, PluginSettingsValidationError) as exc:
        raise PluginSettingsReadError(PLUGIN_SETTINGS_INVALID_REASON) from exc


def list_plugin_settings(
    path: Path,
    *,
    limit: int,
) -> tuple[PluginSettingsSnapshot, ...]:
    normalized_limit = _validate_limit(limit)
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLitePluginSettingsStore(connection).list(limit=normalized_limit)
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise PluginSettingsReadError(PLUGIN_SETTINGS_READ_FAILED_REASON) from exc
    except (PluginSettingsStorageError, PluginSettingsValidationError) as exc:
        raise PluginSettingsReadError(PLUGIN_SETTINGS_INVALID_REASON) from exc


def _snapshot_from_row(row: sqlite3.Row) -> PluginSettingsSnapshot:
    try:
        envelope = decode_json(row["value_json"])
    except (JsonCodecError, KeyError, TypeError) as exc:
        raise PluginSettingsStorageError(
            "plugin settings projection must contain valid JSON."
        ) from exc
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


def _validate_projection_values(
    *,
    plugin_id: str,
    plugin_version: str,
    manifest_digest: str,
    revision: str,
    settings: Mapping[str, Any],
) -> PluginSettingsSnapshot:
    try:
        return PluginSettingsSnapshot(
            plugin_id=plugin_id,
            plugin_version=plugin_version,
            manifest_digest=manifest_digest,
            revision=revision,
            settings=settings,
            created_at=_VALIDATION_TIMESTAMP,
            updated_at=_VALIDATION_TIMESTAMP,
        )
    except (TypeError, PluginSettingsValidationError) as exc:
        raise PluginSettingsStorageError("plugin settings projection values are invalid.") from exc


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
