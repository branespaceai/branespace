"""Fresh direct binding rows beside prompt-retained canonical catalog graphs."""

from functools import lru_cache
from importlib import import_module
from sys import modules

from branespace.data_layer.transactions.admission_rows import phase_record_observations
from branespace.data_layer.transactions.phase import StorageObservationPhase
from branespace.kernel.domain.tools.remote.client_selections import (
    REMOTE_CLIENT_SELECTION_EVENTS,
    remote_client_selection_id,
)
from branespace.kernel.domain.tools.remote.sources import REMOTE_SOURCE_EVENTS
from branespace.kernel.ports.tools.catalog_operations import CatalogBindingRows

from .selections import _bind, _table


def _latest(identity_field, key, kinds, *, dialect):
    if dialect == "sqlite":
        match = f"json_extract(payload_json,'$.{identity_field}')={_bind(dialect, key)}"
    elif dialect == "postgresql":
        match = f"(payload_json::jsonb->>'{identity_field}') COLLATE \"C\"={_bind(dialect, key)}"
    else:
        native = import_module(f"branespace.data_layer.{dialect}.database.event_queries")
        match = native.identity_match(identity_field, key)
    kinds = ",".join("'" + kind + "'" for kind in kinds)
    query = (f"SELECT * FROM {_table(dialect, 'events')} WHERE event_type IN ({kinds}) "
             f"AND ({match}) ORDER BY sequence DESC")
    return query + (" FETCH FIRST 1 ROWS ONLY" if dialect == "oracle" else
                    " OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY" if dialect == "sqlserver" else " LIMIT 1")


def _binding_context(store, *, dialect, implementations):
    from .catalogs import _saved_readers_match

    readers, dependencies = implementations
    if type(store) is not readers[0][0]:
        return None
    transactions = object.__getattribute__(store, "_transactions")
    connection = object.__getattribute__(store, "_connection")
    phase = transactions._storage_phase
    if type(phase) is not StorageObservationPhase:
        return None
    session = phase.session
    phase.graph_participant("catalog_operations")
    selections = phase.graph_participant("remote_client_selections")
    connections = session.connections
    if type(selections) is not readers[4][0] or type(connections) is not readers[8][0]:
        return None
    catalog_fields = object.__getattribute__(store, "__dict__")
    selection_fields = object.__getattribute__(selections, "__dict__")
    owners = (store, *(catalog_fields[name] for name in ("_events", "_branes", "_relations")),
              selections, *(selection_fields[name] for name in ("_events", "_branes", "_relations")), connections)
    if not _saved_readers_match(owners, readers, dependencies, connection):
        return None
    catalog = modules[type(store).__module__]
    if dialect == "sqlite" and not (
        store._memo_eligible()
        and type(catalog.native_sqlite_connection(connection)) is catalog.sqlite3.Connection
        and connection.row_factory is catalog.sqlite3.Row and connection.text_factory is str
    ):
        return None
    if (session.catalog_operations is not store or session.transactions is not transactions
            or session._connection is not connection or transactions._connection is not connection
            or selections._transactions is not transactions or connections._transactions is not transactions):
        raise ValueError("Catalog binding rows belong to another storage owner.")
    phase.require_scope(phase.scope)
    return connection, connections


def binding_guard_ready(store, *, dialect, implementations):
    """Check this session's exact native composition without executing a statement."""
    return _binding_context(store, dialect=dialect, implementations=implementations) is not None


def saved_binding_guard(store, original, *, dialect, implementations):
    """Read exact binding heads beside proven lineage; never authorize an exit."""
    context = _binding_context(store, dialect=dialect, implementations=implementations)
    if context is None:
        return NotImplemented
    phase = store._transactions._storage_phase
    value = original.record.payload
    source_id, connection_id = value["authority_scope"]["remote_source_id"], value["connection_id"]

    def acquire():
        return _read_binding_rows(store, original, context=context, dialect=dialect)

    records = phase_record_observations(phase)
    if records is None:
        return acquire()
    return records.read(("catalog_operations", ("saved_binding", source_id, connection_id)),
        acquire, related=lambda facts: {
            ("connections", ("active_revision", connection_id)): (facts.connection, facts.connection_revision),
        })


def _read_binding_rows(store, original, *, context, dialect):
    from .catalogs import _CONNECTION_FIELDS, _EVENT

    connection, connections = context
    value = original.record.payload
    source_id = value["authority_scope"]["remote_source_id"]
    connection_module = modules[type(connections).__module__]
    parameters = dict(
        connection_id=value["connection_id"], source_id=source_id,
        selection_id=remote_client_selection_id(source_id=source_id, connection_id=value["connection_id"]),
        source=connection_module.CONNECTION_EVENT_SOURCE,
        created=connection_module.CONNECTION_CREATED_EVENT_TYPE,
        updated=connection_module.CONNECTION_UPDATED_EVENT_TYPE,
        disabled=connection_module.CONNECTION_DISABLED_EVENT_TYPE,
        deleted=connection_module.CONNECTION_DELETED_EVENT_TYPE,
    )
    query, columns = _binding_statement(dialect, connection_module._LATEST_EVENT)
    with store._read_snapshot():
        if dialect in ("sqlite", "postgresql"):
            cursor = connection.execute(query, parameters)
            try:
                rows = cursor.fetchmany(2)
            finally:
                cursor.close()
        else:
            native = import_module(f"branespace.data_layer.{dialect}.database.statements")
            rows = native.rows(connection, query, parameters)
        if len(rows) != 1:
            raise ValueError("Current catalog binding is unavailable.")
        row = rows[0]
        decoder = connection_module.record_from_row if dialect == "sqlite" else connection_module._record
        current, revision = connection_module._active_record(
            decoder({name: row["connection_" + name] for name in _CONNECTION_FIELDS}),
            None if row["c_sequence"] is None else {name: row["c_" + name] for name in _EVENT},
        )
        return CatalogBindingRows(current, revision, tuple(row[name] for name in columns))


@lru_cache(maxsize=8)
def _binding_statement(dialect, connection_head):
    from .catalogs import _CONNECTION_FIELDS, _EVENT

    if dialect in ("sqlite", "postgresql"):
        marker = "?" if dialect == "sqlite" else "%s"
        for name in ("source", "created", "updated", "disabled", "deleted", "connection_id"):
            connection_head = connection_head.replace(marker, _bind(dialect, name), 1)
    selection_head = _latest("selection_id", "selection_id", REMOTE_CLIENT_SELECTION_EVENTS, dialect=dialect)
    source_head = _latest("source_brane_id", "source_id", REMOTE_SOURCE_EVENTS, dialect=dialect)
    columns = tuple("connection_" + name for name in _CONNECTION_FIELDS) + tuple(
        alias + "_" + name for alias in ("c", "s", "r") for name in _EVENT
    )
    query = ("WITH binding_connection AS (" + connection_head + "),binding_selection AS ("
             + selection_head + "),binding_source AS (" + source_head + ") SELECT "
             + ",".join("p." + name + " AS connection_" + name for name in _CONNECTION_FIELDS)
             + "," + ",".join(alias + "." + name + " AS " + alias + "_" + name
                                 for alias in ("c", "s", "r") for name in _EVENT)
             + " FROM " + _table(dialect, "connections") + " p "
             "LEFT JOIN binding_connection c ON 1=1 LEFT JOIN binding_selection s ON 1=1 "
             "LEFT JOIN binding_source r ON 1=1 WHERE p.connection_id=" + _bind(dialect, "connection_id"))
    return query, columns
