"""Fresh direct binding rows beside prompt-retained canonical catalog graphs."""

import json
from contextlib import closing, suppress
from functools import lru_cache
from importlib import import_module
from itertools import islice
from sys import modules

from branespace.data_layer.common.agent_custody.graph_sets.rowsets import oracle_json_parameter
from branespace.data_layer.common.agent_custody.graph_sets.selections import _bind, _table
from branespace.data_layer.common.transactions.admission_rows import phase_record_observations
from branespace.data_layer.common.transactions.fact_readers import scoped_grant_components
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.domain.tools.remote.client_selections import (
    REMOTE_CLIENT_SELECTION_EVENTS,
    remote_client_selection_id,
)
from branespace.kernel.domain.tools.remote.sources import REMOTE_SOURCE_EVENTS
from branespace.kernel.ports.tools.catalog_operations import CatalogBindingRows


def _latest(identity_field, key, kinds, *, dialect):
    if dialect == "sqlite":
        match = f"json_extract(payload_json,'$.{identity_field}')={_bind(dialect, key)}"
    elif dialect == "postgresql":
        match = f"(payload_json::jsonb->>'{identity_field}') COLLATE \"C\"={_bind(dialect, key)}"
    else:
        native = import_module(f"branespace.data_layer.{dialect}.database.event_queries")
        match = native.identity_match(identity_field, key)
    kinds = ",".join("'" + kind + "'" for kind in kinds)
    query = (
        f"SELECT * FROM {_table(dialect, 'events')} WHERE event_type IN ({kinds}) "
        f"AND ({match}) ORDER BY sequence DESC"
    )
    return query + (
        " FETCH FIRST 1 ROWS ONLY"
        if dialect == "oracle"
        else " OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
        if dialect == "sqlserver"
        else " LIMIT 1"
    )


def _binding_context(store, *, dialect, implementations):
    from branespace.data_layer.common.agent_custody.graph_sets.catalogs import _saved_readers_match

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
    owners = (
        store,
        *(catalog_fields[name] for name in ("_events", "_branes", "_relations")),
        selections,
        *(selection_fields[name] for name in ("_events", "_branes", "_relations")),
        connections,
    )
    if not _saved_readers_match(owners, readers, dependencies, connection):
        return None
    catalog = modules[type(store).__module__]
    if dialect == "sqlite" and not (
        store._memo_eligible()
        and type(catalog.native_sqlite_connection(connection)) is catalog.sqlite3.Connection
        and connection.row_factory is catalog.sqlite3.Row
        and connection.text_factory is str
    ):
        return None
    if (
        session.catalog_operations is not store
        or session.transactions is not transactions
        or session._connection is not connection
        or transactions._connection is not connection
        or selections._transactions is not transactions
        or connections._transactions is not transactions
    ):
        raise ValueError("Catalog binding rows belong to another storage owner.")
    phase.require_scope(phase.scope)
    return connection, connections


def binding_guard_ready(store, *, dialect, implementations):
    """Check this session's exact native composition without executing a statement."""
    return _binding_context(store, dialect=dialect, implementations=implementations) is not None


def _current_grant_owner(components, grant):
    ctes, keys, fields, joins, params = components.grants.current_grant_query_parts(grant)
    fields = (
        *fields,
        "k.record_role AS direct_role",
        "k.record_key AS direct_key",
        "k.record_position AS direct_position",
    )
    return (
        (
            *ctes,
            "catalog_grant_key(record_role,record_key,record_position) AS ("
            + " UNION ".join(keys)
            + ")",
            "catalog_client_grant AS (SELECT "
            + ",".join(fields)
            + " FROM catalog_grant_key k "
            + " ".join(joins)
            + ")",
        ),
        tuple(field.rsplit(" AS ", 1)[1] for field in fields),
        params,
    )


def acquire_client_selection(
    store,
    source_id,
    connection_id,
    *,
    dialect,
    implementations,
    include_saved=True,
    grant=None,
    include_binding=False,
):
    """Read the active connection, optional custom source and requested saved intent together."""
    from branespace.data_layer.common.agent_custody.graph_sets import selections
    from branespace.data_layer.common.agent_custody.graph_sets.catalogs import (
        _CONNECTION_FIELDS,
        _EVENT,
    )
    from branespace.data_layer.common.authorization_journal.source import remote_graph
    from branespace.data_layer.common.authorization_journal.source.provenance import (
        provenance_readers_match,
    )
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
    from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
    from branespace.kernel.ports.tools.remote_client_selections import (
        RemoteClientSelectionPersistenceError,
    )

    try:
        custom = require_correlation_id(source_id)
    except ValueError:
        custom = None
    if custom is None and not include_saved:
        return NotImplemented
    context = _binding_context(store, dialect=dialect, implementations=implementations)
    if context is None:
        return NotImplemented
    connection, connections = context
    phase = store._transactions._storage_phase
    if phase.scope is not None and not fixed_writer_reads_excluded(phase.session):
        return NotImplemented
    retained = phase_record_observations(phase)
    if retained is None:
        return NotImplemented
    grant_owner = None
    if grant is not None:
        components = scoped_grant_components(store, dialect)
        if components is None:
            return NotImplemented
        grant_owner = _current_grant_owner(components, grant)
    sources = phase.graph_participant("remote_sources")
    if custom is not None:
        source_module = modules[type(sources).__module__]
        source_program = getattr(source_module, "_GRAPH_READERS", None)
        if (
            source_program is None
            or sources._connection is not connection
            or sources._transactions is not store._transactions
            or not remote_graph.source_graph_eligible(sources, source_program)
            or not provenance_readers_match(source_module._SOURCE_DEPENDENCIES)
        ):
            return NotImplemented
    selected = phase.graph_participant("remote_client_selections")
    identity = remote_client_selection_id(source_id=source_id, connection_id=connection_id)
    conn_module = modules[type(connections).__module__]

    def acquire():
        cut = phase.read_checkpoint(phase.scope)
        ctes, source_fields = (
            ((), ()) if custom is None else remote_graph.source_graph_parts(dialect)
        )
        head = _connection_head(dialect, conn_module._LATEST_EVENT)
        prefix = (*ctes, "current_client_connection AS (" + head + ")")
        connection_fields = tuple(f"p.{name} AS conn_{name}" for name in _CONNECTION_FIELDS)
        event_fields = tuple(f"e.{name} AS parent_{name}" for name in _EVENT)
        fields = (*connection_fields, *event_fields, *source_fields)
        values = dict(
            connection_id=connection_id,
            source=conn_module.CONNECTION_EVENT_SOURCE,
            created=conn_module.CONNECTION_CREATED_EVENT_TYPE,
            updated=conn_module.CONNECTION_UPDATED_EVENT_TYPE,
            disabled=conn_module.CONNECTION_DISABLED_EVENT_TYPE,
            deleted=conn_module.CONNECTION_DELETED_EVENT_TYPE,
        )
        binding_join = ""
        if include_binding:
            selection = _latest(
                "selection_id",
                "binding_selection_id",
                REMOTE_CLIENT_SELECTION_EVENTS,
                dialect=dialect,
            )
            source = _latest(
                "source_brane_id", "binding_source_id", REMOTE_SOURCE_EVENTS, dialect=dialect
            )
            prefix += (
                "binding_selection AS (" + selection + ")",
                "binding_source AS (" + source + ")",
            )
            fields += tuple(
                f"{alias}.{name} AS binding_{alias}_{name}"
                for alias in ("s", "r")
                for name in _EVENT
            )
            binding_join = " LEFT JOIN binding_selection s ON 1=1 LEFT JOIN binding_source r ON 1=1"
            values.update(binding_selection_id=identity, binding_source_id=source_id)
        if custom is not None:
            values.update(remote_graph.source_graph_parameters(custom))
        grant_join = ""
        if grant_owner is not None:
            grant_ctes, grant_names, bindings = grant_owner
            prefix += grant_ctes
            fields += tuple(f"cg.{name} AS {name}" for name in grant_names)
            values.update(bindings)
            grant_join = " CROSS JOIN catalog_client_grant cg"
        prefix = ",".join(prefix)
        names = tuple(field.rsplit(" AS ", 1)[1] for field in fields)
        data = (
            "SELECT p.connection_id AS id,"
            + ",".join(fields)
            + " FROM "
            + _table(dialect, "connections")
            + " p LEFT JOIN current_client_connection e ON 1=1"
            + binding_join
            + grant_join
            + " WHERE p.connection_id="
            + _bind(dialect, "connection_id")
        )
        if include_saved:
            query, args, event = selections._selection_query(
                identity,
                dialect,
                catalog_parts=(prefix, data, names, values),
            )
        else:
            from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder

            query, args, event = "WITH " + prefix + " " + data, values, event_decoder(dialect)
        if dialect in ("sqlite", "postgresql"):
            rows = connection.execute(query, args)
        else:
            native = import_module(f"branespace.data_layer.{dialect}.database.statements")
            rows = native.iter_rows(connection, query, args)
        with closing(rows):
            raw = tuple(islice(rows, 257))
        if len(raw) > 256:
            return NotImplemented
        headers = (
            [row for row in raw if row["record_role"] == "cs_catalog"] if include_saved else raw
        )
        if len(headers) != 1:
            return NotImplemented
        header = (
            {name: headers[0]["cs_catalog_" + name] for name in names}
            if include_saved
            else headers[0]
        )
        decoder = conn_module.record_from_row if dialect == "sqlite" else conn_module._record
        active = conn_module._active_record(
            decoder({name: header["conn_" + name] for name in _CONNECTION_FIELDS}),
            None
            if header["parent_sequence"] is None
            else {name: header["parent_" + name] for name in _EVENT},
        )
        graph = (
            None
            if custom is None
            else remote_graph.decode_source_graph(
                sources,
                custom,
                remote_graph.source_graph_groups(header, dialect),
                event=event,
                with_head=True,
            )
        )
        intent = NotImplemented
        if include_saved:
            with suppress(ValueError, TypeError, KeyError, RemoteClientSelectionPersistenceError):
                intent = selections._decode_selection_rows(
                    selected,
                    identity,
                    (row for row in raw if row["record_role"] != "cs_catalog"),
                    dialect=dialect,
                    event=event,
                )
        current_grant = None
        if grant_owner is not None:
            record = {name: header[name] for name in grant_names}
            record.update(
                record_role=header["direct_role"],
                record_key=header["direct_key"],
                record_position=header["direct_position"],
            )
            current_grant = components.grants.decode_current_grant_records((record,), grant)
        binding = None
        if include_binding:
            # The exact raw column order is shared with _binding_statement.
            heads = tuple(header["conn_" + name] for name in _CONNECTION_FIELDS) + tuple(
                header[prefix + name]
                for prefix in ("parent_", "binding_s_", "binding_r_")
                for name in _EVENT
            )
            binding = CatalogBindingRows(*active, heads)
        phase.require_read_unchanged(phase.scope, cut)
        return active, graph, intent, current_grant, binding

    def related(result):
        if result is NotImplemented:
            return {}
        active, graph, intent, current_grant, binding = result
        shared = {("connections", ("active_revision", connection_id)): active}
        if binding is not None:
            shared[("catalog_operations", ("saved_binding", source_id, connection_id))] = binding
        if grant is not None:
            shared[("catalog_operations", ("direct_authority", connection_id, grant))] = (
                active,
                current_grant,
            )
        if graph is not None:
            shared[("remote_sources", ("source", source_id))] = graph.source
            shared[("remote_sources", ("source_facts", source_id))] = graph
            shared[("remote_sources", ("current_head", source_id))] = graph.head_rows
        if intent is not NotImplemented:
            shared[("remote_client_selections", identity)] = intent
        return shared

    key = ("client_selection", source_id, connection_id, include_saved, grant)
    if include_binding:
        key = (*key, "binding")
    result = retained.read(("catalog_operations", key), acquire, related=related)
    return NotImplemented if result is NotImplemented else None


def current_catalog_authority(store, record, *, dialect, implementations):
    """Acquire the direct grant and active connection in one fresh statement at the exit."""
    context = _binding_context(store, dialect=dialect, implementations=implementations)
    if context is None:
        return NotImplemented
    connection, connections = context
    components = scoped_grant_components(store, dialect)
    if components is None:
        return NotImplemented
    retained = phase_record_observations(store._transactions._storage_phase)
    key = (
        "catalog_operations",
        ("direct_authority", record.payload["connection_id"], record.grant),
    )

    def acquire():
        return _read_direct_authority(connection, connections, components, record, dialect)

    return acquire() if retained is None else retained.read(key, acquire)


def _read_direct_authority(connection, connections, components, record, dialect):
    from branespace.data_layer.common.agent_custody.graph_sets.catalogs import (
        _CONNECTION_FIELDS,
        _EVENT,
    )
    from branespace.data_layer.common.transactions.query_parts import statement

    module = modules[type(connections).__module__]
    bind = _bind(dialect, "connection_id")
    part = (
        ["catalog_connection_event AS (" + _connection_head(dialect, module._LATEST_EVENT) + ")"],
        [
            "SELECT 'catalog_connection' AS record_role,'1' AS record_key,NULL AS record_position"
            + (" FROM DUAL" if dialect == "oracle" else "")
        ],
        ["c." + name + " AS catalog_conn_" + name for name in _CONNECTION_FIELDS]
        + ["e." + name + " AS catalog_event_" + name for name in _EVENT],
        [
            "LEFT JOIN "
            + _table(dialect, "connections")
            + " c ON k.record_role='catalog_connection' "
            "AND c.connection_id=" + bind,
            "LEFT JOIN catalog_connection_event e ON k.record_role='catalog_connection'",
        ],
        dict(
            connection_id=record.payload["connection_id"],
            source=module.CONNECTION_EVENT_SOURCE,
            created=module.CONNECTION_CREATED_EVENT_TYPE,
            updated=module.CONNECTION_UPDATED_EVENT_TYPE,
            disabled=module.CONNECTION_DISABLED_EVENT_TYPE,
            deleted=module.CONNECTION_DELETED_EVENT_TYPE,
        ),
    )
    sql, values = statement(
        (part, components.grants.current_grant_query_parts(record.grant)),
        dialect=dialect,
        maximum_rows=2,
    )
    rows = components.read(connection, sql, values)
    (row,) = (item for item in rows if item["record_role"] == "catalog_connection")
    decoder = module.record_from_row if dialect == "sqlite" else module._record
    active = module._active_record(
        None
        if row["catalog_conn_connection_id"] is None
        else decoder({name: row["catalog_conn_" + name] for name in _CONNECTION_FIELDS}),
        None
        if row["catalog_event_sequence"] is None
        else {name: row["catalog_event_" + name] for name in _EVENT},
    )
    grant = components.grants.decode_current_grant_records(
        tuple(item for item in rows if item["record_role"] != "catalog_connection"), record.grant
    )
    return active, grant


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
    return records.read(
        ("catalog_operations", ("saved_binding", source_id, connection_id)),
        acquire,
        related=lambda facts: {
            ("connections", ("active_revision", connection_id)): (
                facts.connection,
                facts.connection_revision,
            ),
        },
    )


def _read_binding_rows(store, original, *, context, dialect):
    from branespace.data_layer.common.agent_custody.graph_sets.catalogs import (
        _CONNECTION_FIELDS,
        _EVENT,
    )

    connection, connections = context
    value = original.record.payload
    source_id = value["authority_scope"]["remote_source_id"]
    connection_module = modules[type(connections).__module__]
    coordinate = source_id, value["connection_id"]
    parameters = _binding_parameters(connection_module, *coordinate)
    ctes, selection, columns = _binding_statement(dialect, connection_module._LATEST_EVENT)
    with store._read_snapshot():
        from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
            entry_catalog_binding,
        )

        rows = entry_catalog_binding(store, coordinate, columns)
        if rows is NotImplemented:
            query = "WITH " + ",".join(ctes) + " " + selection
            if dialect in ("sqlite", "postgresql"):
                with closing(connection.execute(query, parameters)) as cursor:
                    rows = cursor.fetchmany(2)
            else:
                native = import_module(f"branespace.data_layer.{dialect}.database.statements")
                rows = native.rows(connection, query, parameters)
        if len(rows) != 1:
            raise ValueError("Current catalog binding is unavailable.")
        row = rows[0]
        decoder = (
            connection_module.record_from_row if dialect == "sqlite" else connection_module._record
        )
        current, revision = connection_module._active_record(
            decoder({name: row["connection_" + name] for name in _CONNECTION_FIELDS}),
            None if row["c_sequence"] is None else {name: row["c_" + name] for name in _EVENT},
        )
        return CatalogBindingRows(current, revision, tuple(row[name] for name in columns))


def _binding_parameters(module, source_id, connection_id):
    return dict(
        connection_id=connection_id,
        source_id=source_id,
        selection_id=remote_client_selection_id(source_id=source_id, connection_id=connection_id),
        source=module.CONNECTION_EVENT_SOURCE,
        created=module.CONNECTION_CREATED_EVENT_TYPE,
        updated=module.CONNECTION_UPDATED_EVENT_TYPE,
        disabled=module.CONNECTION_DISABLED_EVENT_TYPE,
        deleted=module.CONNECTION_DELETED_EVENT_TYPE,
    )


def readback_binding_part(dialect, coordinate, connections):
    ctes, selection, fields = _binding_statement(dialect, connections._LATEST_EVENT)
    parameters = _binding_parameters(connections, *coordinate)
    definitions = (*ctes, "visit_saved_binding AS (" + selection + ")")
    for key in sorted(parameters, key=len, reverse=True):
        definitions = tuple(
            query.replace(_bind(dialect, key), _bind(dialect, "visit_binding_" + key))
            for query in definitions
        )
    return (
        definitions,
        (
            "SELECT 'visit_saved_binding' AS record_role,'1' AS record_key,"
            "0 AS record_position FROM visit_saved_binding",
        ),
        tuple("binding." + field + " AS visit_binding_" + field for field in fields),
        ("LEFT JOIN visit_saved_binding binding ON k.record_role='visit_saved_binding'",),
        {"visit_binding_" + key: value for key, value in parameters.items()},
    )


@lru_cache(maxsize=8)
def _connection_head(dialect, connection_head):
    if dialect in ("sqlite", "postgresql"):
        marker = "?" if dialect == "sqlite" else "%s"
        for name in ("source", "created", "updated", "disabled", "deleted", "connection_id"):
            connection_head = connection_head.replace(marker, _bind(dialect, name), 1)
    return connection_head


@lru_cache(maxsize=8)
def _binding_statement(dialect, connection_head):
    from branespace.data_layer.common.agent_custody.graph_sets.catalogs import (
        _CONNECTION_FIELDS,
        _EVENT,
    )

    connection_head = _connection_head(dialect, connection_head)
    selection_head = _latest(
        "selection_id", "selection_id", REMOTE_CLIENT_SELECTION_EVENTS, dialect=dialect
    )
    source_head = _latest("source_brane_id", "source_id", REMOTE_SOURCE_EVENTS, dialect=dialect)
    columns = tuple("connection_" + name for name in _CONNECTION_FIELDS) + tuple(
        alias + "_" + name for alias in ("c", "s", "r") for name in _EVENT
    )
    ctes = (
        "binding_connection AS (" + connection_head + ")",
        "binding_selection AS (" + selection_head + ")",
        "binding_source AS (" + source_head + ")",
    )
    query = (
        "SELECT "
        + ",".join("p." + name + " AS connection_" + name for name in _CONNECTION_FIELDS)
        + ","
        + ",".join(
            alias + "." + name + " AS " + alias + "_" + name
            for alias in ("c", "s", "r")
            for name in _EVENT
        )
        + " FROM "
        + _table(dialect, "connections")
        + " p "
        "LEFT JOIN binding_connection c ON 1=1 LEFT JOIN binding_selection s ON 1=1 "
        "LEFT JOIN binding_source r ON 1=1 WHERE p.connection_id=" + _bind(dialect, "connection_id")
    )
    return ctes, query, columns


def _selected_inventory_rows(dialect, source):
    """Return ordinal, exact ASCII digest and strict inventory-member shape."""
    if dialect == "sqlite":
        return (
            "SELECT CAST(i.key AS INTEGER)+1 AS ordinal,i.value COLLATE BINARY AS digest,"
            "CASE WHEN i.type='text' AND length(i.value)=71 AND length(CAST(i.value AS BLOB))=71 "
            "AND substr(i.value,1,7)='sha256:' AND substr(i.value,8) NOT GLOB '*[^0-9a-f]*' "
            f"THEN 1 ELSE 0 END AS valid FROM json_each({source}) i"
        )
    if dialect == "postgresql":
        return (
            "SELECT i.ordinal,(i.item#>>'{}') COLLATE \"C\" AS digest,"
            "CASE WHEN jsonb_typeof(i.item)='string' AND octet_length(i.item#>>'{}')=71 AND "
            "(i.item#>>'{}') ~ '^sha256:[0-9a-f]{64}$' THEN 1 ELSE 0 END AS valid "
            f"FROM jsonb_array_elements({source}) WITH ORDINALITY AS i(item,ordinal)"
        )
    if dialect == "mysql":
        item = f"JSON_EXTRACT({source},CONCAT('$[',i.ordinal-1,']'))"
        return (
            "SELECT i.ordinal,i.digest COLLATE utf8mb4_0900_bin AS digest,"
            f"CASE WHEN JSON_TYPE({item}) COLLATE utf8mb4_0900_bin='STRING' AND OCTET_LENGTH(i.digest)=71 AND "
            "REGEXP_LIKE(i.digest COLLATE utf8mb4_0900_bin,'^sha256:[0-9a-f]{64}$','c') "
            "THEN 1 ELSE 0 END AS valid "
            f"FROM JSON_TABLE({source},'$[*]' COLUMNS(ordinal FOR ORDINALITY,"
            "digest VARCHAR(284) PATH '$' NULL ON ERROR)) i"
        )
    if dialect == "oracle":
        return (
            "SELECT i.ordinal,i.digest,CASE WHEN LENGTHB(i.digest)=71 AND "
            "REGEXP_LIKE(i.digest,'^sha256:[0-9a-f]{64}$','c') THEN 1 ELSE 0 END AS valid "
            f"FROM JSON_TABLE({source},'$[*]' COLUMNS(ordinal FOR ORDINALITY,"
            "digest VARCHAR2(284) PATH '$.stringOnly()' NULL ON ERROR)) i"
        )
    if dialect == "sqlserver":
        return (
            "SELECT CONVERT(int,i.[key])+1 AS ordinal,i.value COLLATE Latin1_General_100_BIN2_UTF8 AS digest,"
            "CASE WHEN i.type=1 AND DATALENGTH(i.value)=142 "
            "AND LEFT(i.value,7) COLLATE Latin1_General_100_BIN2_UTF8='sha256:' "
            "AND SUBSTRING(i.value,8,64) COLLATE Latin1_General_100_BIN2_UTF8 NOT LIKE '%[^0-9a-f]%' "
            f"THEN 1 ELSE 0 END AS valid FROM OPENJSON({source}) i"
        )
    raise ValueError("Unknown catalog storage dialect.")


def _selected_inventory_shape(dialect):
    payload = "later.payload_json"
    if dialect == "sqlite":
        return (
            f"json_extract({payload},'$.tool_definition_digests')",
            f"json_type({payload},'$.tool_definition_digests')='array'",
            f"json_type({payload},'$.accepted_count')='integer'",
            f"json_extract({payload},'$.accepted_count')",
        )
    if dialect == "postgresql":
        return (
            f"{payload}::jsonb->'tool_definition_digests'",
            f"jsonb_typeof({payload}::jsonb->'tool_definition_digests')='array'",
            f"({payload}::jsonb->'accepted_count')::text ~ '^(0|[1-9][0-9]{{0,2}})$'",
            f"({payload}::jsonb->>'accepted_count')::integer",
        )
    if dialect == "mysql":
        return (
            f"JSON_EXTRACT({payload},'$.tool_definition_digests')",
            f"JSON_TYPE(JSON_EXTRACT({payload},'$.tool_definition_digests')) COLLATE utf8mb4_0900_bin='ARRAY'",
            f"JSON_TYPE(JSON_EXTRACT({payload},'$.accepted_count')) COLLATE utf8mb4_0900_bin='INTEGER'",
            f"JSON_EXTRACT({payload},'$.accepted_count')",
        )
    if dialect == "oracle":
        return (
            f"JSON_QUERY({payload},'$.tool_definition_digests' RETURNING CLOB)",
            f"JSON_EXISTS({payload},'$.tool_definition_digests?(@.type() == \"array\")')",
            (
                f"REGEXP_LIKE(JSON_QUERY({payload},'$.accepted_count' WITH WRAPPER),"
                "'^\\[(0|[1-9][0-9]{0,2})\\]$','c')"
            ),
            f"JSON_VALUE({payload},'$.accepted_count.numberOnly()' RETURNING NUMBER)",
        )
    return (
        f"JSON_QUERY({payload},'$.tool_definition_digests')",
        f"LEFT(LTRIM(JSON_QUERY({payload},'$.tool_definition_digests')),1)='['",
        (
            f"EXISTS (SELECT 1 FROM OPENJSON({payload}) v WHERE v.[key]='accepted_count' AND v.type=2 "
            "AND v.value=CONVERT(varchar(4),TRY_CONVERT(int,v.value)))"
        ),
        f"TRY_CONVERT(int,JSON_VALUE({payload},'$.accepted_count'))",
    )


def _selected_inventory_version(dialect, value):
    payload = "later.payload_json"
    if dialect == "sqlite":
        return (
            f"json_type({payload},'$.schema_version')='integer' "
            f"AND json_extract({payload},'$.schema_version')={value}"
        )
    if dialect == "postgresql":
        return f"({payload}::jsonb->'schema_version')::text='{value}'"
    if dialect == "mysql":
        return (
            f"JSON_TYPE(JSON_EXTRACT({payload},'$.schema_version')) COLLATE utf8mb4_0900_bin='INTEGER' "
            f"AND JSON_EXTRACT({payload},'$.schema_version')={value}"
        )
    if dialect == "oracle":
        return f"JSON_QUERY({payload},'$.schema_version' WITH WRAPPER)='[{value}]'"
    return (
        f"EXISTS (SELECT 1 FROM OPENJSON({payload}) v WHERE v.[key]='schema_version' "
        f"AND v.type=2 AND v.value='{value}')"
    )


def selected_currentness_query(query, parameters, *, selected_definitions, dialect):
    """Add one bounded selected-set predicate to the existing lineage query."""
    if selected_definitions is None:
        return query, parameters
    parameters = (
        dict(parameters)
        if isinstance(parameters, dict)
        else {str(index): value for index, value in enumerate(parameters, 1)}
    )
    selected = sorted({digest for _, digest in selected_definitions})
    if dialect == "oracle":
        bind, selected_parameters = oracle_json_parameter("sc_selected", selected)
        parameters.update(selected_parameters)
    else:
        parameters["sc_selected"] = json.dumps(selected, separators=(",", ":"))
        bind = ":sc_selected" if dialect == "sqlite" else "%(sc_selected)s"
    source, array, count_type, count = _selected_inventory_shape(dialect)
    expected = _selected_inventory_rows(
        dialect, bind + ("::jsonb" if dialect == "postgresql" else "")
    )
    actual = _selected_inventory_rows(dialect, source)
    valid = (
        f"{_selected_inventory_version(dialect, 2)} AND {array} AND {count_type} AND {count} BETWEEN 0 AND 128 "
        f"AND (SELECT count(*) FROM ({actual}) ci)={count} "
        f"AND NOT EXISTS (SELECT 1 FROM (SELECT ci.*,LAG(digest) OVER (ORDER BY ordinal) AS previous_digest "
        f"FROM ({actual}) ci) ordered_inventory WHERE valid=0 OR previous_digest>=digest) "
        f"AND NOT EXISTS (SELECT 1 FROM ({expected}) selected_inventory WHERE NOT EXISTS "
        f"(SELECT 1 FROM ({actual}) observed_inventory WHERE observed_inventory.digest=selected_inventory.digest))"
    )
    marker = "ORDER BY later.sequence"
    # Each owner's existing query has one first-conflict ORDER BY. Keep its
    # exact source/client/connection joins, seek predicates and row bound.
    if query.count(marker) != 1:
        raise ValueError("Catalog currentness query is not the pinned shape.")
    order = query.index(marker)
    start = query.rfind("AND coalesce", 0, order)
    if start < 0:
        raise ValueError("Catalog currentness digest predicate is not the pinned shape.")
    whole_catalog_changed = query[start + 4 : order].strip()
    predicate = (
        f"AND (CASE WHEN ({_selected_inventory_version(dialect, 1)}) AND NOT ({whole_catalog_changed}) THEN 0 "
        f"WHEN {valid} THEN 0 ELSE 1 END)=1 "
    )
    return query[:start] + predicate + query[order:], parameters
