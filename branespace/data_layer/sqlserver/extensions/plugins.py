"""Plugin lifecycle projection in the caller's SQLServer transaction."""

import hashlib
from datetime import UTC, datetime, timedelta

from branespace.data_layer.sqlserver.database.statements import execute, ordered_text_keys, row
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginLifecycleValidationError,
    validate_durable_plugin_lifecycle_state,
    validate_lifecycle_identifier,
    validate_lifecycle_string,
    validate_lifecycle_version,
)

_UTC_NOW = "CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z'"


class SQLServerPluginLifecycleStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    def install(self, *, plugin_id, name, version, source_root, manifest_path):
        self._transactions.require_writable(self._connection)
        values = _release(plugin_id, name, version, source_root, manifest_path)
        # Read before insert also refuses a digest collision with another ID.
        if self.get(plugin_id) is not None:
            raise PluginLifecycleValidationError("plugin is already installed.")
        execute(
            self._connection,
            (
                "INSERT INTO plugin_lifecycle (plugin_key, plugin_id, name, version, "
                "source_root, manifest_path, state) VALUES (%(plugin_key)s, %(plugin_id)s, "
                "%(name)s, %(version)s, %(source_root)s, %(manifest_path)s, 'installed')"
            ),
            values,
        )
        return self._required(plugin_id)

    def get(self, plugin_id):
        record = row(
            self._connection,
            "SELECT * FROM plugin_lifecycle WHERE plugin_key=%(plugin_key)s",
            {"plugin_key": _plugin_key(plugin_id)},
        )
        if record is None:
            return None
        if record["plugin_id"] != plugin_id:
            raise PluginLifecycleValidationError("plugin identifier index is inconsistent.")
        return _record(record)

    def replace_release(self, *, plugin_id, name, version, source_root, manifest_path):
        self._transactions.require_writable(self._connection)
        values = _release(plugin_id, name, version, source_root, manifest_path)
        current = self._required(plugin_id)
        # Replacement is a later release even when two writes share the same
        # millisecond. Compare native UTC strings to the exact successor value.
        successor = (
            (datetime.fromisoformat(current.updated_at).astimezone(UTC) + timedelta(milliseconds=1))
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        parameters = {key: value for key, value in values.items() if key != "plugin_id"}
        _changed(
            execute(
                self._connection,
                (
                    f"UPDATE plugin_lifecycle SET name=%(name)s, version=%(version)s, "
                    f"state='installed', source_root=%(source_root)s, "
                    f"manifest_path=%(manifest_path)s, updated_at=GREATEST("
                    f"{_UTC_NOW}"
                    f",%(successor)s) WHERE plugin_key=%(plugin_key)s"
                ),
                parameters | {"successor": successor},
            )
        )
        return self._required(plugin_id)

    def update_state(self, *, plugin_id, state):
        self._transactions.require_writable(self._connection)
        plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
        state = validate_durable_plugin_lifecycle_state(state)
        self._required(plugin_id)
        _changed(
            execute(
                self._connection,
                f"UPDATE plugin_lifecycle SET state=%(state)s, updated_at={_UTC_NOW} WHERE plugin_key=%(plugin_key)s",
                {"state": state.value, "plugin_key": _plugin_key(plugin_id)},
            )
        )
        return self._required(plugin_id)

    def list_records(self, *, limit=None):
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 10001):
            raise ValueError("lifecycle inventory limit is invalid.")
        with self._transactions.coherent_read():
            self._transactions.require_readable(self._connection)
            candidates = ordered_text_keys(
                self._connection,
                "SELECT plugin_key, plugin_id FROM plugin_lifecycle",
                None,
                key=_inventory_key,
                limit=limit,
            )
            return tuple(self._required(record["plugin_id"]) for record in candidates)

    def _required(self, plugin_id):
        value = self.get(plugin_id)
        if value is None:
            raise PluginLifecycleValidationError(f"plugin is not installed: {plugin_id}.")
        return value


def _plugin_key(plugin_id):
    return hashlib.sha256(plugin_id.encode("utf-8")).digest()


def _inventory_key(record):
    plugin_id = validate_lifecycle_identifier("plugin_id", record["plugin_id"])
    if record["plugin_key"] != _plugin_key(plugin_id):
        raise PluginLifecycleValidationError("plugin inventory index is inconsistent.")
    return plugin_id


def _release(plugin_id, name, version, source_root, manifest_path):
    plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
    return {
        "plugin_key": _plugin_key(plugin_id),
        "plugin_id": plugin_id,
        "name": validate_lifecycle_string("name", name),
        "version": validate_lifecycle_version(version),
        "source_root": validate_lifecycle_string("source_root", source_root),
        "manifest_path": validate_lifecycle_string("manifest_path", manifest_path),
    }


def _changed(count):
    if count != 1:
        raise PluginLifecycleValidationError("plugin lifecycle projection is unavailable.")


def _record(record):
    return PluginLifecycleRecord(
        plugin_id=record["plugin_id"],
        name=record["name"],
        version=record["version"],
        source_root=record["source_root"],
        manifest_path=record["manifest_path"],
        state=PluginLifecycleState(record["state"]),
        installed_at=record["installed_at"],
        updated_at=record["updated_at"],
    )
