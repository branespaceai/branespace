"""Complete catalog journal and projection inputs in one native statement.

Historical facts only: callers still perform their current authority checks.
Unusually large unrelated graphs use the original complete reader, never a
truncated graph. Every adapter keeps its existing replay and graph validators.
"""

from collections import defaultdict
from contextlib import closing, nullcontext
from functools import lru_cache
from importlib import import_module
from sys import modules
from types import FunctionType

from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    native_readers_match,
    read_graph_observation,
)
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.client_selections import remote_client_selection_id
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_EVENT_SOURCE,
    CATALOG_EVENTS,
)
from branespace.kernel.domain.tools.remote.selection import catalog_selection_matches
from branespace.kernel.ports.tools.catalog_operations import (
    CatalogObservationChanged,
    CatalogOperation,
    CatalogPersistenceUnavailable,
    PublicSavedBindingFacts,
)

from .read import _rows
from .selections import _bind, _table

_CONNECTION_FIELDS = (
    "connection_id",
    "display_name",
    "connection_type_id",
    "declaring_plugin_id",
    "connection_type_digest",
    "status",
    "settings_json",
    "secret_refs_json",
    "created_at",
    "updated_at",
    "disabled_at",
    "deleted_at",
)

_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_FIELDS = {
    "history": _EVENT,
    "lineage": _EVENT,
    "parent": _EVENT,
    "brane": ("id", "brane_type", "source_event_id", "created_at"),
    "relation": (
        "id",
        "relation_type",
        "source_event_id",
        "created_at",
        "weight",
        "schema_version",
    ),
    "participant": ("relation_id", "position", "role", "target_type", "target_id"),
    "adjacency": (
        "anchor_target_type",
        "anchor_target_id",
        "relation_type",
        "source_event_sequence",
        "relation_id",
        "peer_role",
        "peer_target_type",
        "peer_target_id",
        "relation_created_at",
        "source_event_id",
    ),
}
_GRAPH_BOUND = 4096


def catalog_projection_writers(implementations):
    """Pin the native event, brane and relation fragments once at adapter load."""
    result = {}
    for cls, methods in implementations[1:]:
        namespace = vars(modules[cls.__module__])
        dependencies = tuple(
            (namespace, name, member)
            for name, member in namespace.items()
            if type(member) is FunctionType
        )
        result[cls] = ((cls, methods),), dependencies
    return result


def catalog_projection_write(store, participant, writers):
    """Acknowledge this primitive's DML only. Parent reads and readback own separate fences."""
    from branespace.data_layer.common.transactions.phase import repository_write

    transactions = store._transactions
    if getattr(transactions, "_storage_phase", None) is None:
        return nullcontext()
    program = writers.get(type(participant))
    if program is None or not _saved_readers_match((participant,), *program, store._connection):
        return nullcontext()
    return repository_write(store, transactions._scope)


def saved_binding_implementations(catalog, selection, connection, events, branes, relations):
    """Pin this finite native composition beside each adapter's graph readers."""
    from branespace.data_layer.common.authorization_journal.catalog import operations
    from branespace.data_layer.common.runtime import connections

    from . import catalog_bindings, selections

    classes = (catalog, events, branes, relations, selection, events, branes, relations, connection)
    owners = tuple(dict.fromkeys(modules[cls.__module__] for cls in classes))
    dependencies = tuple(
        (vars(owner), key, value)
        for owner in (*owners, modules[__name__], selections, catalog_bindings, operations)
        for key, value in vars(owner).items()
        if type(value) is FunctionType or key == "_LATEST_EVENT"
    )
    # Adapters bind the helpers directly. Pin the globals those helpers read too.
    shared = vars(connections)
    dependencies += tuple(
        (shared, key, shared[key])
        for key in (
            "_SNAPSHOT_FIELDS",
            "ConnectionValidationError",
            "ConnectionDefaultRecord",
            "ConnectionStatus",
            "hashlib",
        )
    )
    return graph_reader_implementations(*classes), dependencies


def _saved_readers_match(owners, implementations, dependencies, connection):
    # Reject replaced lookup/descriptor paths before probing bound methods.
    # In particular a self-restoring __getattribute__ cannot opt itself in.
    for owner, (cls, methods) in zip(owners, implementations, strict=True):
        if type(owner) is not cls or cls.__getattribute__ is not object.__getattribute__:
            return False
        instance = object.__getattribute__(owner, "__dict__")
        if any(
            cls.__dict__.get(name) is not descriptor or name in instance
            for name, descriptor in methods
        ):
            return False
    return all(
        namespace.get(name) is value for namespace, name, value in dependencies
    ) and native_readers_match(owners, implementations, connection)


def _saved_catalog_part(original, *, dialect, catalog, connections, selected_definitions=None):
    """Compose the existing currentness query and exact lifecycle projection."""
    ctes, currentness, parameters = catalog._currentness_parts(
        original, selected_definitions=selected_definitions
    )
    value = original.record.payload
    connection_values = (
        connections.CONNECTION_EVENT_SOURCE,
        connections.CONNECTION_CREATED_EVENT_TYPE,
        connections.CONNECTION_UPDATED_EVENT_TYPE,
        connections.CONNECTION_DISABLED_EVENT_TYPE,
        connections.CONNECTION_DELETED_EVENT_TYPE,
        value["connection_id"],
    )
    names = ("source", "created", "updated", "disabled", "deleted", "connection_id")
    latest = connections._LATEST_EVENT
    if dialect in ("sqlite", "postgresql"):
        marker = "?" if dialect == "sqlite" else "%s"
        for name in names:
            latest = latest.replace(marker, _bind(dialect, name), 1)
    parameters = {**parameters, **dict(zip(names, connection_values, strict=True))}
    fields = (
        ("id", "sequence", "conflict_payload_json")
        + tuple("connection_" + name for name in _CONNECTION_FIELDS)
        + tuple("fact_" + name for name in _EVENT)
    )
    query = (
        "SELECT '1' AS id,q.sequence,q.conflict_payload_json,"
        + ",".join(f"c.{name} AS connection_{name}" for name in _CONNECTION_FIELDS)
        + ","
        + ",".join(f"e.{name} AS fact_{name}" for name in _EVENT)
        + " FROM ("
        + currentness
        + ") q LEFT JOIN "
        + _table(dialect, "connections")
        + " c ON c.connection_id="
        + _bind(dialect, "connection_id")
        + " LEFT JOIN ("
        + latest
        + ") e ON 1=1"
    )
    return ctes, query, fields, parameters


def read_public_saved_binding_facts(
    store,
    revision,
    *,
    source_id,
    readiness_revision,
    scope,
    dialect,
    implementations,
    selected_definitions=None,
):
    """Two finite acquisitions in one already admitted phase, without callbacks.

    The first complete canonical journal supplies connection locators. The
    second streams all selection history beside current connection/conflict
    facts. No observation or result is retained for another invocation.
    """
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    from .selections import _decode_selection_rows, _selection_query

    readers, dependencies = implementations
    if type(revision) is not int or not 0 < revision < 2**63:
        raise ValueError("Saved catalog revision is invalid.")
    if (
        type(store) is not readers[0][0]
        or type(readiness_revision) is not int
        or readiness_revision < revision
    ):
        return NotImplemented
    transactions = object.__getattribute__(store, "_transactions")
    phase = transactions._storage_phase
    if type(phase) is not StorageObservationPhase:
        return NotImplemented
    session, connection = phase.session, object.__getattribute__(store, "_connection")
    phase.graph_participant("catalog_operations")
    selections = phase.graph_participant("remote_client_selections")
    connections = session.connections
    if type(selections) is not readers[4][0] or type(connections) is not readers[8][0]:
        return NotImplemented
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
        return NotImplemented
    if (
        session.catalog_operations is not store
        or session.transactions is not transactions
        or session._connection is not connection
        or transactions._connection is not connection
        or selections._transactions is not transactions
        or connections._transactions is not transactions
    ):
        raise ValueError("Saved catalog facts belong to another storage owner.")
    phase.require_scope(scope)
    catalog = modules[readers[0][0].__module__]
    if dialect == "sqlite" and not (
        store._memo_eligible()
        and type(catalog.native_sqlite_connection(connection)) is catalog.sqlite3.Connection
        and connection.row_factory is catalog.sqlite3.Row
        and connection.text_factory is str
    ):
        return NotImplemented
    connection_module = modules[readers[8][0].__module__]
    with store._boundary():
        original = store.historical_observation_at(revision)
        value = original.record.payload
        if (
            value["authority_scope"]["remote_source_id"] != source_id
            or value["authority_scope"]["bearer_response_guard_digest"] is not None
            or value["credential_fences"]["credential_revision"] is not None
        ):
            raise ValueError("Saved catalog facts are not the selected public source.")
        identity = remote_client_selection_id(
            source_id=source_id, connection_id=value["connection_id"]
        )
        query, parameters, event = _selection_query(
            identity,
            dialect,
            catalog_parts=_saved_catalog_part(
                original,
                dialect=dialect,
                catalog=catalog,
                connections=connection_module,
                selected_definitions=selected_definitions,
            ),
        )
        cursor = (
            connection.execute(query, parameters)
            if dialect in ("sqlite", "postgresql")
            else import_module(f"branespace.data_layer.{dialect}.database.statements").iter_rows(
                connection, query, parameters
            )
        )
        current_rows = []

        def selection_rows():
            for row in cursor:
                if row["record_role"] == "cs_catalog":
                    current_rows.append(row)
                    if len(current_rows) > 1:
                        raise ValueError("Saved catalog facts are ambiguous.")
                else:
                    yield row

        with closing(cursor):
            saved = _decode_selection_rows(
                selections, identity, selection_rows(), dialect=dialect, event=event
            )
        if len(current_rows) != 1 or current_rows[0]["cs_catalog_sequence"] != revision:
            raise ValueError("Saved catalog observation is unavailable.")
        row = current_rows[0]
        if row["cs_catalog_conflict_payload_json"] is not None:
            fact = parse_bounded_json(row["cs_catalog_conflict_payload_json"], maximum_bytes=32_768)
            conflict = store.get(fact["operation_id"])
            if conflict is None or conflict.state != "observed":
                raise ValueError
            raise CatalogObservationChanged("catalog_observation_changed")
        decoder = (
            connection_module.record_from_row if dialect == "sqlite" else connection_module._record
        )
        record = (
            None
            if row["cs_catalog_connection_connection_id"] is None
            else decoder(
                {name: row["cs_catalog_connection_" + name] for name in _CONNECTION_FIELDS}
            )
        )
        fact = (
            None
            if row["cs_catalog_fact_sequence"] is None
            else {name: row["cs_catalog_fact_" + name] for name in _EVENT}
        )
        record, connection_revision = connection_module._active_record(record, fact)
        readiness = (
            original
            if readiness_revision == revision
            else store.historical_observation_at(readiness_revision)
        )
        if (
            readiness.record.payload["authority_scope"] != value["authority_scope"]
            or readiness.record.payload["connection_id"] != value["connection_id"]
            or readiness.record.payload["connection_revision"] != value["connection_revision"]
            or readiness.record.grant != original.record.grant
            or not catalog_selection_matches(
                readiness,
                selected_definitions,
                original_catalog_digest=original.terminal_fact["catalog_digest"],
            )
        ):
            raise CatalogPersistenceUnavailable("catalog_observation_changed")
        if not _saved_readers_match(owners, readers, dependencies, connection):
            raise ValueError("Saved catalog readers changed during acquisition.")
        phase.require_scope(scope)
        return PublicSavedBindingFacts(
            original, readiness_revision, readiness, saved, record, connection_revision
        )


def _identity(dialect):
    if dialect == "sqlite":
        return "json_extract(payload_json,'$.operation_id')"
    if dialect == "postgresql":
        return "(payload_json::jsonb->>'operation_id') COLLATE \"C\""
    native = import_module(f"branespace.data_layer.{dialect}.database.event_queries")
    return native.identity_key("operation_id")


def _catalog_query(identities, dialect, *, revisions=()):
    sql, maximum, kinds, fixed = _catalog_statement(dialect, len(identities), len(revisions))
    parameters = dict(fixed)
    parameters.update((f"cg_id{i}", value) for i, value in enumerate(identities))
    parameters.update((f"cg_rev{i}", value) for i, value in enumerate(revisions))
    return sql, parameters, maximum, kinds


@lru_cache(maxsize=80)
def _catalog_statement(dialect, identity_count, revision_count):
    parameters = {}
    events, participants = _table(dialect, "events"), _table(dialect, "relation_participants")
    if not revision_count:
        requested = " UNION ALL ".join(
            "SELECT " + _bind(dialect, f"cg_id{i}") + (" FROM dual" if dialect == "oracle" else "")
            for i in range(identity_count)
        )
        ctes = ["cg_requested(operation_id) AS (" + requested + ")"]
    else:
        revisions = ",".join(_bind(dialect, f"cg_rev{i}") for i in range(revision_count))
        ctes = [
            f"cg_history AS (SELECT * FROM {events} WHERE sequence IN ({revisions}))",
            "cg_requested(operation_id) AS (SELECT " + _identity(dialect) + " FROM cg_history)",
        ]
    ids = "SELECT operation_id FROM cg_requested"
    if dialect == "sqlite":
        # Fixed contract kinds must match the partial lineage index predicate.
        # Bound kinds make SQLite scan all catalog events for every identity.
        kinds = ",".join("'" + value.replace("'", "''") + "'" for value in CATALOG_EVENTS)
    else:
        parameters.update({f"cg_kind{i}": value for i, value in enumerate(CATALOG_EVENTS)})
        kinds = ",".join(_bind(dialect, f"cg_kind{i}") for i in range(len(CATALOG_EVENTS)))
    if dialect in ("sqlite", "postgresql"):
        predicate = _identity(dialect) + "=requested.operation_id"
    else:
        native = import_module(f"branespace.data_layer.{dialect}.database.event_queries")
        match = (
            native.catalog_operation_match("cg_identity")
            if dialect == "oracle"
            else native.identity_match("operation_id", "cg_identity")
        )
        predicate = match.replace(_bind(dialect, "cg_identity"), "requested.operation_id")
    bound = 3 * (identity_count or revision_count) + 1
    lineage = (
        "SELECT "
        + (f"TOP ({bound}) " if dialect == "sqlserver" else "")
        + f"events.* FROM cg_requested requested CROSS JOIN {events} "
        f"WHERE event_type IN ({kinds}) AND ({predicate}) ORDER BY sequence"
    )
    if dialect != "sqlserver":
        lineage += f" FETCH FIRST {bound} ROWS ONLY" if dialect == "oracle" else f" LIMIT {bound}"
    queries = {
        "lineage": lineage,
        # Projection IDs locate rows only. The original replay checks their
        # canonical revisions, complete payloads and exact causal participants.
        "parent": f"SELECT * FROM {events} WHERE id IN (SELECT target_id FROM {participants} "
        f"WHERE relation_id IN ({ids}) AND target_type='event' AND role IN ('connection','grant'))",
        "brane": f"SELECT * FROM {_table(dialect, 'branes')} WHERE id IN ({ids})",
        "relation": f"SELECT * FROM {_table(dialect, 'relations')} WHERE id IN ({ids}) OR id IN "
        f"(SELECT relation_id FROM {_table(dialect, 'relation_participants')} "
        f"WHERE target_type='brane' AND target_id IN ({ids}))",
        "participant": f"SELECT * FROM {_table(dialect, 'relation_participants')} "
        "WHERE relation_id IN (SELECT id FROM cg_relation)",
    }
    if dialect == "oracle":
        # Locate the small identity set before joining complete rows. An OR
        # between these two membership probes scans the relation inventory and
        # repeats that cost when acquiring its participants. UNION keeps every
        # adjacent relation while deduplicating identities, as the OR did.
        ctes.append(
            "cg_parent_keys AS (SELECT /*+ LEADING(requested p) USE_NL(p) INDEX(p) */ "
            "DISTINCT p.target_id AS id FROM cg_requested requested "
            "JOIN relation_participants p ON p.relation_id=requested.operation_id "
            "WHERE p.target_type='event' AND p.role IN ('connection','grant'))"
        )
        queries["parent"] = (
            "SELECT /*+ LEADING(k e) NO_MERGE(k) USE_NL(e) INDEX(e) */ e.* "
            "FROM cg_parent_keys k JOIN events e ON e.id=k.id"
        )
        queries["relation"] = (
            "SELECT /*+ LEADING(candidate r) USE_NL(r) INDEX(r) */ r.* FROM relations r JOIN ("
            "SELECT operation_id AS id FROM cg_requested UNION "
            "SELECT /*+ LEADING(requested p) USE_NL(p) "
            "INDEX(p relation_participants_target_idx) */ p.relation_id AS id "
            "FROM cg_requested requested JOIN relation_participants p "
            "ON p.target_type='brane' AND p.target_id=requested.operation_id"
            ") candidate ON r.id=candidate.id"
        )
        queries["participant"] = (
            "SELECT /*+ LEADING(r p) USE_NL(p) INDEX(p) */ p.* "
            "FROM cg_relation r JOIN relation_participants p ON p.relation_id=r.id"
        )
    if dialect == "sqlite":
        queries["adjacency"] = (
            "SELECT *,ROW_NUMBER() OVER (ORDER BY relation_id,anchor_target_type,"
            "anchor_target_id,peer_role,peer_target_type,peer_target_id) AS ordinal "
            f"FROM relation_adjacency WHERE relation_id IN ({ids})"
        )
    # Preserve SQLite's schema-sensitive reconstruction witness without another
    # driver call; explicit closed columns otherwise hide added event columns.
    metadata = (
        ["(SELECT schema_version FROM pragma_schema_version) AS cg_schema_version"]
        if dialect == "sqlite"
        else []
    )
    parts = [(ctes, [], metadata, [], parameters)]
    if revision_count:
        queries["history"] = None  # Already defined before the identity locator.
    for kind, query in queries.items():
        name, alias = "cg_" + kind, "v_" + kind
        key = "relation_id" if kind in ("participant", "adjacency") else "id"
        position = (
            "position" if kind == "participant" else "ordinal" if kind == "adjacency" else "0"
        )
        parts.append(
            (
                [] if query is None else [name + " AS (" + query + ")"],
                [
                    f"SELECT '{name}' AS record_role,{key} AS record_key,{position} AS record_position FROM {name}"
                ],
                [f"{alias}.{field} AS {name}_{field}" for field in _FIELDS[kind]],
                [
                    f"LEFT JOIN {name} {alias} ON k.record_role='{name}' AND {alias}.{key}=k.record_key"
                    + (f" AND {alias}.{position}=k.record_position" if position != "0" else "")
                ],
                {},
            )
        )
    maximum = _GRAPH_BOUND + bound + revision_count
    sql, parameters = statement(parts, dialect=dialect, maximum_rows=maximum)
    return sql, maximum, tuple(queries), tuple(parameters.items())


def _acquire(connection, identities, dialect, *, revisions=()):
    sql, parameters, maximum, queries = _catalog_query(identities, dialect, revisions=revisions)
    rows = _rows(connection, sql, parameters, dialect)
    if len(rows) > maximum:
        return None
    groups = {kind: [] for kind in queries}
    for row in rows:
        kind = row["record_role"].removeprefix("cg_")
        groups[kind].append({field: row[f"cg_{kind}_{field}"] for field in _FIELDS[kind]})
    if (
        sum(len(rows) for kind, rows in groups.items() if kind not in ("history", "lineage"))
        > _GRAPH_BOUND
    ):
        return None
    if dialect == "sqlite":
        groups["schema_version"] = tuple({row["cg_schema_version"] for row in rows})
    return groups


def latest_catalogs(store, selectors, *, dialect, head_query):
    """Seek one latest reservation per source, then replay the complete journals together."""
    from branespace.kernel.domain.substrate.connections import validate_connection_id

    if type(selectors) is not tuple or len(selectors) > 64:
        raise ValueError("Catalog selectors exceed the supported bound.")
    for source_id, connection_id in selectors:
        validate_connection_id(connection_id)
        if type(source_id) is not str or not 1 <= len(source_id) <= 255:
            raise ValueError("Invalid catalog source.")
    unique = tuple(dict.fromkeys(selectors))
    if not unique:
        return ()
    with store._read_snapshot():
        identities = {}
        for start in range(0, len(unique), 8):
            group = unique[start : start + 8]
            sql = _latest_statement(head_query, dialect, len(group))
            parameters = {"ch_source": CATALOG_EVENT_SOURCE, "ch_kind": CATALOG_EVENTS[0]}
            for index, (source, connection) in enumerate(group):
                parameters[f"ch_source{index}"] = source
                parameters[f"ch_connection{index}"] = connection
            rows = _rows(store._connection, sql, parameters, dialect)
            if len(rows) != 1:
                raise ValueError("Catalog head evidence is ambiguous.")
            for index, selector in enumerate(group):
                value = rows[0][f"head_{index}"]
                if value is not None:
                    identities[selector] = parse_bounded_json(value, maximum_bytes=32_768)[
                        "operation_id"
                    ]
        acquired = store.get_many(tuple(identities.values())) if identities else ()
        results = dict(zip(identities, acquired, strict=True))
        for selector, result in results.items():
            if (
                result is None
                or (
                    result.record.payload["authority_scope"]["remote_source_id"],
                    result.record.payload["connection_id"],
                )
                != selector
            ):
                raise ValueError("Catalog reservation belongs to another source.")
        return tuple(results.get(selector) for selector in selectors)


@lru_cache(maxsize=48)
def _latest_statement(head_query, dialect, count):
    columns = []
    for i in range(count):
        names = ("ch_source", "ch_kind", f"ch_source{i}", f"ch_connection{i}")
        head = head_query
        for j, name in enumerate(names, 1):
            marker = (
                "?"
                if dialect == "sqlite"
                else "%s"
                if dialect == "postgresql"
                else f":{j}"
                if dialect == "oracle"
                else f"%({j})s"
            )
            head = head.replace(marker, _bind(dialect, name), 1)
        columns.append(f"({head}) AS head_{i}")
    return "SELECT " + ",".join(columns) + (" FROM dual" if dialect == "oracle" else "")


def read_catalog_batch(store, identities, *, dialect, memo=None):
    requested = tuple(dict.fromkeys(identities))
    graph = _acquire(store._connection, requested, dialect)
    if graph is None:
        return NotImplemented
    return _decode_catalog_batch(store, identities, graph, dialect=dialect, memo=memo)


def read_historical_catalog(
    store, revision, *, dialect, implementations, event_decoder, memo=None, readiness_revision=None
):
    owners = (store, store._events, store._branes, store._relations)
    if not native_readers_match(owners, implementations, store._connection):
        return NotImplemented

    revisions = (revision,) if readiness_revision is None else (revision, readiness_revision)
    if readiness_revision is not None:
        from branespace.data_layer.common.transactions.observations import (
            fixed_writer_reads_excluded,
        )
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase

        phase = store._transactions._storage_phase
        if (
            type(revision) is not int
            or type(readiness_revision) is not int
            or not 0 < revision < readiness_revision < 2**63
            or type(phase) is not StorageObservationPhase
            or phase.scope is not None
            and not fixed_writer_reads_excluded(phase.session)
        ):
            return NotImplemented

    def read():
        graph = _acquire(store._connection, (), dialect, revisions=revisions)
        if graph is None:
            return NotImplemented
        events = tuple(
            event_decoder(row) for row in sorted(graph["history"], key=lambda row: row["sequence"])
        )
        if tuple(event.sequence for event in events) != revisions or any(
            (event.source, event.event_type) != (CATALOG_EVENT_SOURCE, CATALOG_EVENTS[2])
            for event in events
        ):
            if readiness_revision is not None:
                return NotImplemented  # The scalar path preserves failure order.
            raise ValueError
        ids = tuple(require_correlation_id(event.payload["operation_id"]) for event in events)
        records = _decode_catalog_batch(store, ids, graph, dialect=dialect, memo=memo)
        for current, event in zip(records, events, strict=True):
            if (
                current is None
                or current.state != "observed"
                or current.terminal_fact != event.payload
            ):
                if readiness_revision is not None:
                    return NotImplemented
                raise ValueError
        return records[0] if readiness_revision is None else records

    return read_graph_observation(
        store,
        ("historical_catalog", *revisions),
        read,
        participant="catalog_operations",
        implementations=implementations,
        retain_writer=dialect != "mysql",
    )


def _decode_catalog_batch(store, identities, graph, *, dialect, memo):
    requested = tuple(dict.fromkeys(identities))
    lineages = defaultdict(list)
    for row in sorted(graph["lineage"], key=lambda row: row["sequence"]):
        identity = parse_bounded_json(row["payload_json"], maximum_bytes=32_768)["operation_id"]
        require_correlation_id(identity)
        if identity not in requested:
            raise ValueError
        lineages[identity].append(row)
        if len(lineages[identity]) > 3:
            raise ValueError("catalog_lineage_exceeds_bound")
    parents = {row["sequence"]: row for row in graph["parent"]}
    branes = {row["id"]: Brane(**row) for row in graph["brane"]}
    members, related, adjacency = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in sorted(graph["participant"], key=lambda row: (row["relation_id"], row["position"])):
        members[row["relation_id"]].append(
            RelationParticipant(
                **{name: value for name, value in row.items() if name != "relation_id"}
            )
        )
    relations = {}
    for row in sorted(graph["relation"], key=lambda row: (row["created_at"], row["id"])):
        relation = Relation(**row, participants=tuple(members[row["id"]]))
        relations[relation.id] = relation
        for target in {
            part.target_id for part in relation.participants if part.target_type == "brane"
        }:
            related[target].append(relation)
    for row in graph.get("adjacency", ()):
        adjacency[row["relation_id"]].append(tuple(row[name] for name in _FIELDS["adjacency"]))

    def reconstruct(identity):
        current, first, expected = store._replay_lineage(
            identity, lineages[identity], parents=parents
        )
        options = (
            {
                "read_related": lambda identity=identity: related[identity],
                "read_adjacency": lambda identity=identity: adjacency[identity],
            }
            if dialect == "sqlite"
            else {"related": related[identity]}
        )
        return store._validated_snapshot(
            current, first, expected, branes.get(identity), relations.get(identity), **options
        )

    if memo is not None:
        # Preserve SQLite's existing bounded pure reconstruction reuse. These
        # witnesses contain every freshly acquired dependency, never authority.
        observations = []
        for identity in identities:
            lineage = lineages[identity]
            selected_relations = {item.id for item in related[identity]} | {identity}
            value = (
                {}
                if not lineage
                else parse_bounded_json(lineage[0]["payload_json"], maximum_bytes=32_768)["record"]
            )
            selected_parents = {value.get("connection_revision"), value.get("grant_event_revision")}
            selected = {
                "lineage": lineage,
                "parent": [row for row in graph["parent"] if row["sequence"] in selected_parents],
                "brane": [row for row in graph["brane"] if row["id"] == identity],
                "relation": [row for row in graph["relation"] if row["id"] in selected_relations],
                "participant": [
                    row for row in graph["participant"] if row["relation_id"] in selected_relations
                ],
                "adjacency": [row for row in graph["adjacency"] if row["relation_id"] == identity],
            }
            groups = [("schema_version", (graph["schema_version"],))]
            for kind, rows in selected.items():
                columns = tuple(rows[0].keys()) if rows else ()
                groups.append(
                    (
                        (kind, columns),
                        tuple(
                            sorted((tuple(row[name] for name in columns) for row in rows), key=repr)
                        ),
                    )
                )
            observations.append((identity, groups))
        return memo._read_observed_batch(
            key=(identities[0], type(store)._get_batch_snapshot),
            observations=observations,
            reconstruct=reconstruct,
            retain=lambda result: type(result) is CatalogOperation,
        )
    result = {identity: reconstruct(identity) for identity in requested}
    return tuple(result[identity] for identity in identities)
