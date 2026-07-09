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
from branespace.kernel.domain.settings import (
    Setting,
    SettingsValidationError,
    require_non_empty,
    validate_setting_value,
)


class SQLiteSettingsStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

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
        row = self._connection.execute(
            """
            SELECT scope_type, scope_id, key, value_json, created_at, updated_at
            FROM settings
            WHERE scope_type = ? AND scope_id = ? AND key = ?
            """,
            (scope_type, scope_id, key),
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
            rows = connection.execute(
                """
                SELECT scope_type, scope_id, key, value_json, created_at, updated_at
                FROM settings
                WHERE scope_type = ? AND scope_id = ?
                ORDER BY key
                LIMIT ?
                """,
                (scope_type, scope_id, limit),
            ).fetchall()
            return tuple(setting_from_row(row) for row in rows)
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise SettingsReadError(SETTINGS_READ_FAILED_REASON) from exc
    except SettingsValidationError as exc:
        raise SettingsReadError(SETTINGS_INVALID_REASON) from exc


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
