"""Plugin lifecycle projection on the selected PostgreSQL transaction."""

from __future__ import annotations

from contextlib import contextmanager

from psycopg import Connection

from branespace.data_layer.common.authorization_journal.source.provenance import (
    activation_dependencies,
    read_activation_configuration,
)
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
from branespace.kernel.services.extensions.plugins.activation_current import (
    ACTIVATION_HISTORY_EVENT_TYPES,
    activation_plugin_id,
    current_activation_fact,
    current_plugin_ids,
    latest_installed_activation_events,
)


class PostgreSQLPluginLifecycleStore:
    def __init__(self, connection: Connection, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def install(self, *, plugin_id, name, version, source_root, manifest_path):
        self._transactions.require_writable(self._connection)
        with _activation_write(self._connection, self._transactions):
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

    def _install(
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

    def remove(self, plugin_id: str) -> None:
        self._transactions.require_writable(self._connection)
        plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
        changed = self._connection.execute(
            "DELETE FROM plugin_lifecycle WHERE plugin_id = %s", (plugin_id,)
        ).rowcount
        if changed != 1:
            raise PluginLifecycleValidationError(f"plugin is not installed: {plugin_id}.")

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

    def observed_activation_facts(self, *, storage_session, plugin_ids):
        return read_activation_configuration(
            self,
            storage_session,
            plugin_ids=plugin_ids,
            dependencies=_ACTIVATION_READERS,
            dialect="postgresql",
        )

    def current_activation_facts(self, *, plugin_ids=None):
        query, parameters = activation_facts_query(plugin_ids=plugin_ids)
        records = self._connection.execute(query, parameters).fetchall()
        return decode_activation_facts(records, plugin_ids=plugin_ids)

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
        parameters = {f"plugin_{index}": value for index, value in enumerate(selected)}
        predicate = (
            " WHERE p.plugin_id IN (" + ",".join("%(" + key + ")s" for key in parameters) + ")"
            if parameters
            else " WHERE 1=0"
        )
    return (
        "SELECT " + ACTIVATION_FACT_COLUMNS + " FROM " + ACTIVATION_FACT_FROM + predicate,
        parameters,
    )


def decode_activation_facts(records, *, plugin_ids=None):
    from branespace.data_layer.postgresql.substrate.events import _event

    selected = current_plugin_ids(plugin_ids)
    result, seen = [], set()
    for record in records:
        lifecycle = _record(record)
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
    parameters = {"plugin": plugin_id, "event_id": event.id, "sequence": event.sequence}
    changed = connection.execute(
        "UPDATE plugin_lifecycle SET activation_event_id=%(event_id)s, "
        "activation_event_sequence=%(sequence)s WHERE plugin_id=%(plugin)s "
        "AND activation_event_sequence<%(sequence)s",
        parameters,
    ).rowcount

    if changed != 1:
        existing = connection.execute(
            "SELECT plugin_id FROM plugin_lifecycle WHERE plugin_id=%(plugin)s",
            {"plugin": plugin_id},
        ).fetchone()
        if changed != 0 or existing is not None:
            raise PluginLifecycleValidationError("plugin activation projection did not advance.")


def _complete_pending_activation(
    connection, transactions, *, plugin_ids=None, require_custody=None
):
    from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore

    query, parameters = activation_facts_query(plugin_ids=plugin_ids)
    query += (
        " AND p.activation_projection_complete=0"
        if " WHERE " in query
        else " WHERE p.activation_projection_complete=0"
    )
    pending = connection.execute(query, parameters).fetchall()
    if not pending:
        return
    wanted = {record["plugin_id"] for record in pending}
    events = PostgreSQLEventStore(connection, transactions).list_events_by_type(
        event_types=ACTIVATION_HISTORY_EVENT_TYPES
    )
    latest = latest_installed_activation_events(events, wanted)
    for record in pending:
        if require_custody is not None:
            require_custody()
        plugin_id = record["plugin_id"]
        _record(record)
        event = latest.get(plugin_id)
        parameters = {
            "plugin": plugin_id,
            "event_id": None if event is None else event.id,
            "sequence": 0 if event is None else event.sequence,
        }
        changed = connection.execute(
            "UPDATE plugin_lifecycle SET activation_event_id=%(event_id)s, "
            "activation_event_sequence=%(sequence)s, activation_projection_complete=1 "
            "WHERE plugin_id=%(plugin)s AND activation_projection_complete=0",
            parameters,
        ).rowcount
        if changed != 1:
            raise PluginLifecycleValidationError("plugin activation backfill conflicted.")


def complete_activation_projection(connection, *, require_custody=None):
    """Explicit migration/maintenance owner; never called from an ordinary read."""
    from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

    if require_custody is not None:
        require_custody()
    transactions = PostgreSQLUnitOfWork(connection)
    with transactions.transaction():
        _complete_pending_activation(connection, transactions, require_custody=require_custody)
        if require_custody is not None:
            require_custody()


@contextmanager
def _activation_write(connection, transactions):
    from branespace.kernel.ports.substrate.transactions import (
        TransactionRollbackOutcomeUnknownError,
    )

    connection.execute("SAVEPOINT plugin_activation_install")
    try:
        yield
        connection.execute("RELEASE SAVEPOINT plugin_activation_install")
    except BaseException:
        try:
            connection.execute("ROLLBACK TO SAVEPOINT plugin_activation_install")
            connection.execute("RELEASE SAVEPOINT plugin_activation_install")
        except BaseException:
            from branespace.data_layer.postgresql.transactions.unit_of_work import (
                discard_after_unconfirmed_rollback,
            )

            discard_after_unconfirmed_rollback(connection, transactions=transactions)
            raise TransactionRollbackOutcomeUnknownError(
                "plugin_activation_install_rollback_unknown"
            ) from None
        raise


_ACTIVATION_READERS = activation_dependencies(PostgreSQLPluginLifecycleStore)
