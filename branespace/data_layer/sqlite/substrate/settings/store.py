from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
    encode_canonical_json,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_SCOPE_TYPE,
    is_plugin_settings_document_coordinate,
)
from branespace.kernel.domain.substrate.settings import (
    Setting,
    SettingsValidationError,
    require_non_empty,
    validate_setting_value,
)


class SQLiteSettingsStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def list_for_scope(self, *, scope_type: str, scope_id: str, limit: int) -> tuple[Setting, ...]:
        scope_type = require_non_empty("scope_type", scope_type)
        scope_id = require_non_empty("scope_id", scope_id)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise SettingsValidationError("limit must be between 1 and 100.")
        return _settings_for_scope(
            self._connection, scope_type=scope_type, scope_id=scope_id, limit=limit
        )

    def set_value(
        self,
        *,
        scope_type: str,
        scope_id: str,
        key: str,
        value: Any,
    ) -> None:
        normalized_scope_type = require_non_empty("scope_type", scope_type)
        normalized_scope_id = require_non_empty("scope_id", scope_id)
        normalized_key = require_non_empty("key", key)
        _reject_plugin_settings_document_coordinate(
            scope_type=normalized_scope_type,
            key=normalized_key,
        )
        validate_setting_value(normalized_key, value)
        try:
            value_json = encode_canonical_json(value)
        except JsonCodecError as exc:
            raise SettingsValidationError("setting value must be JSON-serializable.") from exc

        self._connection.execute(
            """
            INSERT INTO settings (scope_type, scope_id, key, value_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(scope_type, scope_id, key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """,
            (normalized_scope_type, normalized_scope_id, normalized_key, value_json),
        )

    def get(self, *, scope_type: str, scope_id: str, key: str) -> Setting | None:
        normalized_scope_type = require_non_empty("scope_type", scope_type)
        normalized_scope_id = require_non_empty("scope_id", scope_id)
        normalized_key = require_non_empty("key", key)
        _reject_plugin_settings_document_coordinate(
            scope_type=normalized_scope_type,
            key=normalized_key,
        )
        row = self._connection.execute(
            """
            SELECT scope_type, scope_id, key, value_json, created_at, updated_at
            FROM settings
            WHERE scope_type = ? AND scope_id = ? AND key = ?
            """,
            (normalized_scope_type, normalized_scope_id, normalized_key),
        ).fetchone()
        if row is None:
            return None
        return setting_from_row(row)


class SettingsReadError(RuntimeError):
    """Raised when settings cannot be read from SQLite."""


SETTINGS_READ_FAILED_REASON = "settings registry could not be read."
SETTINGS_INVALID_REASON = "settings registry contains invalid data."


def read_settings_for_scope(
    path: Path,
    *,
    scope_type: str,
    scope_id: str,
    limit: int,
) -> tuple[Setting, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            return _settings_for_scope(
                connection, scope_type=scope_type, scope_id=scope_id, limit=limit
            )
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise SettingsReadError(SETTINGS_READ_FAILED_REASON) from exc
    except SettingsValidationError as exc:
        raise SettingsReadError(SETTINGS_INVALID_REASON) from exc


def _settings_for_scope(connection, *, scope_type, scope_id, limit):
    rows = connection.execute(
        """
        SELECT scope_type, scope_id, key, value_json, created_at, updated_at
        FROM settings
        WHERE scope_type = ? AND scope_id = ?
          AND NOT (scope_type = ? AND key = ?)
        ORDER BY key COLLATE BINARY LIMIT ?
        """,
        (scope_type, scope_id, PLUGIN_SETTINGS_SCOPE_TYPE, PLUGIN_SETTINGS_DOCUMENT_KEY, limit),
    ).fetchall()
    return tuple(setting_from_row(row) for row in rows)


def setting_from_row(row: sqlite3.Row) -> Setting:
    try:
        value = decode_json(row["value_json"])
    except JsonCodecError as exc:
        raise SettingsValidationError("setting value must decode from valid JSON.") from exc
    return Setting(
        scope_type=row["scope_type"],
        scope_id=row["scope_id"],
        key=row["key"],
        value=value,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _reject_plugin_settings_document_coordinate(*, scope_type: str, key: str) -> None:
    if is_plugin_settings_document_coordinate(scope_type=scope_type, key=key):
        raise SettingsValidationError(
            "plugin settings documents require the typed plugin settings store."
        )
