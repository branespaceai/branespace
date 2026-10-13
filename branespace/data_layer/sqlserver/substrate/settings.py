"""Generic Settings and native rows shared by typed settings owners."""

import hashlib
import json

from branespace.data_layer.sqlserver.database.statements import execute, ordered_text_keys, row
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_SCOPE_TYPE,
    is_plugin_settings_document_coordinate,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.settings import (
    Setting,
    SettingsValidationError,
    require_non_empty,
    validate_setting_value,
)

_UTC_NOW = "CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z'"
_COORDINATE = "coordinate_key, scope_type, scope_id, setting_key"


class SQLServerSettingsStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions
        self._rows = _SettingRows(connection, transactions)

    def set_value(self, *, scope_type, scope_id, key, value) -> None:
        self._transactions.require_writable(self._connection)
        coordinate = _generic_coordinate(scope_type, scope_id, key)
        validate_setting_value(coordinate[2], value)
        self._rows.upsert(coordinate, encode(value))

    def get(self, *, scope_type, scope_id, key) -> Setting | None:
        record = self._rows.get(_generic_coordinate(scope_type, scope_id, key))
        return None if record is None else _setting(record)

    def list_for_scope(self, *, scope_type, scope_id, limit) -> tuple[Setting, ...]:
        scope_type = require_non_empty("scope_type", scope_type)
        scope_id = require_non_empty("scope_id", scope_id)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise SettingsValidationError("limit must be between 1 and 100.")
        return tuple(
            _setting(record) for record in self._rows.for_scope(scope_type, scope_id, limit=limit)
        )


class _SettingRows:
    """Physical projection access; public and typed owners validate their values."""

    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    def get(self, coordinate):
        record = row(
            self._connection,
            "SELECT * FROM settings WHERE coordinate_key=%(coordinate_key)s",
            {"coordinate_key": _key(coordinate)},
        )
        if record is not None:
            _require_coordinate(record, coordinate)
        return record

    def upsert(self, coordinate, value_json, *, updated_at=None):
        self._transactions.require_writable(self._connection)
        current = self.get(coordinate)
        parameters = {"coordinate_key": _key(coordinate), "value_json": value_json}
        timestamp = _UTC_NOW if updated_at is None else "%(updated_at)s"
        if updated_at is not None:
            parameters["updated_at"] = updated_at
        if current is None:
            execute(
                self._connection,
                (
                    f"INSERT INTO settings (coordinate_key, scope_key, document_key, "
                    f"scope_type, scope_id, setting_key, value_json, updated_at) VALUES "
                    f"(%(coordinate_key)s, %(scope_key)s, %(document_key)s, %(scope_type)s, "
                    f"%(scope_id)s, %(setting_key)s, %(value_json)s, "
                    f"{timestamp}"
                    f")"
                ),
                parameters
                | {
                    "scope_key": _key(coordinate[:2]),
                    "document_key": _key((coordinate[0], coordinate[2])),
                    "scope_type": coordinate[0],
                    "scope_id": coordinate[1],
                    "setting_key": coordinate[2],
                },
            )
        elif (
            execute(
                self._connection,
                (
                    f"UPDATE settings SET value_json=%(value_json)s, updated_at="
                    f"{timestamp}"
                    f" WHERE coordinate_key=%(coordinate_key)s"
                ),
                parameters,
            )
            != 1
        ):
            raise SettingsValidationError("setting projection is unavailable.")

    def for_scope(self, scope_type, scope_id, *, limit):
        def sort_key(record):
            if (record["scope_type"], record["scope_id"]) != (scope_type, scope_id):
                raise SettingsValidationError("setting scope index is inconsistent.")
            return record["setting_key"]

        with self._transactions.coherent_read():
            self._transactions.require_readable(self._connection)
            candidates = ordered_text_keys(
                self._connection,
                (
                    f"SELECT "
                    f"{_COORDINATE}"
                    f" FROM settings WHERE scope_key=%(scope_key)s AND NOT ((CASE WHEN "
                    f"CONVERT(varbinary(max),scope_type)=CONVERT(varbinary(max),%(plugin_scope_t"
                    f"ype)s) THEN 0 WHEN scope_type IS NULL OR %(plugin_scope_type)s IS NULL "
                    f"THEN NULL ELSE 1 END)=0 AND (CASE WHEN "
                    f"CONVERT(varbinary(max),setting_key)=CONVERT(varbinary(max),%(plugin_docume"
                    f"nt)s) THEN 0 WHEN setting_key IS NULL OR %(plugin_document)s IS NULL THEN "
                    f"NULL ELSE 1 END)=0)"
                ),
                {
                    "scope_key": _key((scope_type, scope_id)),
                    "plugin_scope_type": PLUGIN_SETTINGS_SCOPE_TYPE,
                    "plugin_document": PLUGIN_SETTINGS_DOCUMENT_KEY,
                },
                key=sort_key,
                limit=limit,
            )
            return self._materialize(candidates)

    def for_document(self, scope_type, setting_key, *, limit):
        def sort_key(record):
            if (record["scope_type"], record["setting_key"]) != (scope_type, setting_key):
                raise SettingsValidationError("setting document index is inconsistent.")
            return record["scope_id"]

        with self._transactions.coherent_read():
            self._transactions.require_readable(self._connection)
            candidates = ordered_text_keys(
                self._connection,
                f"SELECT {_COORDINATE} FROM settings WHERE document_key=%(document_key)s",
                {"document_key": _key((scope_type, setting_key))},
                key=sort_key,
                limit=limit,
            )
            return self._materialize(candidates)

    def _materialize(self, candidates):
        result = []
        for candidate in candidates:
            coordinate = tuple(
                candidate[name] for name in ("scope_type", "scope_id", "setting_key")
            )
            record = self.get(coordinate)
            if record is None or record["coordinate_key"] != candidate["coordinate_key"]:
                raise SettingsValidationError("setting inventory is inconsistent.")
            result.append(record)
        return tuple(result)


def _generic_coordinate(scope_type, scope_id, key):
    coordinate = (
        require_non_empty("scope_type", scope_type),
        require_non_empty("scope_id", scope_id),
        require_non_empty("key", key),
    )
    if is_plugin_settings_document_coordinate(scope_type=coordinate[0], key=coordinate[2]):
        raise SettingsValidationError("plugin settings documents require the typed settings store.")
    return coordinate


def _key(values):
    return hashlib.sha256(encode(list(values)).encode("utf-8")).digest()


def _require_coordinate(record, coordinate):
    if tuple(record[name] for name in ("scope_type", "scope_id", "setting_key")) != coordinate:
        raise SettingsValidationError("setting coordinate index is inconsistent.")
    if record["scope_key"] != _key(coordinate[:2]) or record["document_key"] != _key(
        (coordinate[0], coordinate[2])
    ):
        raise SettingsValidationError("setting lookup index is inconsistent.")


def encode(value):
    return json.dumps(
        to_json_compatible(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def decode(value):
    try:
        return to_json_compatible(
            json.loads(value, object_pairs_hook=json_object_without_duplicate_keys)
        )
    except TypeError, ValueError, RecursionError:
        pass
    raise SettingsValidationError("settings projection must contain valid JSON.")


def _setting(record):
    try:
        return Setting(
            scope_type=record["scope_type"],
            scope_id=record["scope_id"],
            key=record["setting_key"],
            value=decode(record["value_json"]),
            created_at=record["created_at"],
            updated_at=record["updated_at"],
        )
    except TypeError, ValueError, RecursionError:
        pass
    raise SettingsValidationError("settings registry contains invalid data.")
