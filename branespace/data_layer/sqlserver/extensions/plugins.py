"""Plugin lifecycle projection in the caller's SQLServer transaction."""

import hashlib
from datetime import UTC, datetime, timedelta

from branespace.data_layer.common.authorization_journal.source.provenance import (
    activation_dependencies,
    read_activation_configuration,
)
from branespace.data_layer.sqlserver.database.statements import (
    execute,
    ordered_text_keys,
    row,
    rows,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginLifecycleValidationError,
    validate_durable_plugin_lifecycle_state,
    validate_lifecycle_identifier,
    validate_lifecycle_string,
    validate_lifecycle_version,
)
from branespace.kernel.services.extensions.plugins.activation_current import (
    ACTIVATION_HISTORY_EVENT_TYPES,
    activation_plugin_id,
    current_activation_fact,
    current_plugin_ids,
    latest_installed_activation_events,
)

_UTC_NOW = "CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z'"


class SQLServerPluginLifecycleStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    def install(self, *, plugin_id, name, version, source_root, manifest_path):
        self._transactions.require_writable(self._connection)
        with self._transactions.savepoint():
            result = self._install(
                plugin_id=plugin_id,
                name=name,
                version=version,
                source_root=source_root,
                manifest_path=manifest_path,
            )
            _complete_pending_activation(
                self._connection, self._transactions, plugin_ids=(plugin_id,)
            )
            return result

    def _install(self, *, plugin_id, name, version, source_root, manifest_path):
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

    def remove(self, plugin_id: str) -> None:
        self._transactions.require_writable(self._connection)
        plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
        self._required(plugin_id)
        _changed(
            execute(
                self._connection,
                "DELETE FROM plugin_lifecycle WHERE plugin_key=%(plugin_key)s",
                {"plugin_key": _plugin_key(plugin_id)},
            )
        )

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

    def observed_activation_facts(self, *, storage_session, plugin_ids):
        return read_activation_configuration(
            self,
            storage_session,
            plugin_ids=plugin_ids,
            dependencies=_ACTIVATION_READERS,
            dialect="sqlserver",
        )

    def current_activation_facts(self, *, plugin_ids=None):
        query, parameters = activation_facts_query(plugin_ids=plugin_ids)
        records = rows(self._connection, query, parameters)
        return decode_activation_facts(records, plugin_ids=plugin_ids)

    def list_records(self, *, limit=None):
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 10001):
            raise ValueError("lifecycle inventory limit is invalid.")
        with self._transactions.coherent_read():
            self._transactions.require_readable(self._connection)
            candidates = ordered_text_keys(
                self._connection,
                "SELECT * FROM plugin_lifecycle",
                None,
                key=_inventory_key,
                limit=limit,
            )
            return tuple(_record(record) for record in candidates)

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


# Exported SQL/decoder pair lets a larger current-state acquisition compose the
# same exact facts without opening a second snapshot or replaying history.
ACTIVATION_FACT_COLUMNS = (
    "p.*, e.sequence AS activation_e_sequence, e.id AS activation_e_id, "
    "e.event_type AS activation_e_event_type, e.actor_id AS activation_e_actor_id, "
    "e.source AS activation_e_source, e.payload_json AS activation_e_payload_json, "
    "e.created_at AS activation_e_created_at"
)
ACTIVATION_FACT_FROM = "plugin_lifecycle p LEFT JOIN events e ON e.id=p.activation_event_id"
_EVENT_FIELDS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


def activation_facts_query(*, plugin_ids=None):
    selected = current_plugin_ids(plugin_ids)
    parameters = {}
    predicate = ""
    if selected is not None:
        parameters = {f"plugin_{index}": _plugin_key(value) for index, value in enumerate(selected)}
        predicate = (
            " WHERE p.plugin_key IN (" + ",".join("%(" + key + ")s" for key in parameters) + ")"
            if parameters
            else " WHERE 1=0"
        )
    return (
        "SELECT " + ACTIVATION_FACT_COLUMNS + " FROM " + ACTIVATION_FACT_FROM + predicate,
        parameters,
    )


def decode_activation_facts(records, *, plugin_ids=None):
    from branespace.data_layer.sqlserver.substrate.events import _event

    selected = current_plugin_ids(plugin_ids)
    result, seen = [], set()
    for record in records:
        lifecycle = _record(record)
        if record["plugin_key"] != _plugin_key(lifecycle.plugin_id):
            raise PluginLifecycleValidationError("plugin identifier index is inconsistent.")
        if lifecycle.plugin_id in seen or (
            selected is not None and lifecycle.plugin_id not in selected
        ):
            raise PluginLifecycleValidationError("plugin activation inventory is inconsistent.")
        seen.add(lifecycle.plugin_id)
        event = (
            None
            if record["activation_e_id"] is None
            else _event({name: record["activation_e_" + name] for name in _EVENT_FIELDS})
        )
        result.append(
            current_activation_fact(
                lifecycle,
                event,
                event_id=record["activation_event_id"],
                event_sequence=record["activation_event_sequence"],
                complete=record["activation_projection_complete"],
            )
        )
    return tuple(sorted(result, key=lambda item: item.lifecycle.plugin_id))


def project_activation_event(connection, event):
    """Called only inside the canonical event append's savepoint."""
    plugin_id = activation_plugin_id(event)
    parameters = {
        "plugin": _plugin_key(plugin_id),
        "event_id": event.id,
        "sequence": event.sequence,
    }
    existing = row(
        connection,
        "SELECT plugin_id FROM plugin_lifecycle WHERE plugin_key=%(plugin)s",
        {"plugin": _plugin_key(plugin_id)},
    )
    if existing is not None and existing["plugin_id"] != plugin_id:
        raise PluginLifecycleValidationError("plugin identifier index is inconsistent.")
    changed = execute(
        connection,
        "UPDATE plugin_lifecycle SET activation_event_id=%(event_id)s, "
        "activation_event_sequence=%(sequence)s WHERE plugin_key=%(plugin)s "
        "AND activation_event_sequence<%(sequence)s",
        parameters,
    )

    if changed != (0 if existing is None else 1):
        raise PluginLifecycleValidationError("plugin activation projection did not advance.")


def _complete_pending_activation(
    connection, transactions, *, plugin_ids=None, require_custody=None
):
    from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore

    query, parameters = activation_facts_query(plugin_ids=plugin_ids)
    query += (
        " AND p.activation_projection_complete=0"
        if " WHERE " in query
        else " WHERE p.activation_projection_complete=0"
    )
    pending = rows(connection, query, parameters)
    if not pending:
        return
    wanted = {record["plugin_id"] for record in pending}
    events = SQLServerEventStore(connection, transactions).list_events_by_type(
        event_types=ACTIVATION_HISTORY_EVENT_TYPES
    )
    latest = latest_installed_activation_events(events, wanted)
    for record in pending:
        if require_custody is not None:
            require_custody()
        plugin_id = record["plugin_id"]
        _record(record)
        if record["plugin_key"] != _plugin_key(plugin_id):
            raise PluginLifecycleValidationError("plugin identifier index is inconsistent.")
        event = latest.get(plugin_id)
        parameters = {
            "plugin": _plugin_key(plugin_id),
            "event_id": None if event is None else event.id,
            "sequence": 0 if event is None else event.sequence,
        }
        changed = execute(
            connection,
            "UPDATE plugin_lifecycle SET activation_event_id=%(event_id)s, "
            "activation_event_sequence=%(sequence)s, activation_projection_complete=1 "
            "WHERE plugin_key=%(plugin)s AND activation_projection_complete=0",
            parameters,
        )
        if changed != 1:
            raise PluginLifecycleValidationError("plugin activation backfill conflicted.")


def complete_activation_projection(connection, *, require_custody=None):
    """Explicit migration/maintenance owner; never called from an ordinary read."""
    from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

    if require_custody is not None:
        require_custody()
    transactions = SQLServerUnitOfWork(connection)
    with transactions.transaction():
        _complete_pending_activation(connection, transactions, require_custody=require_custody)
        if require_custody is not None:
            require_custody()


_ACTIVATION_READERS = activation_dependencies(SQLServerPluginLifecycleStore)
