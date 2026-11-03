"""Complete catalog journal and projection inputs in one native statement.

Historical facts only: callers still perform their current authority checks.
Unusually large unrelated graphs use the original complete reader, never a
truncated graph. Every adapter keeps its existing replay and graph validators.
"""

from collections import defaultdict
from importlib import import_module

from branespace.data_layer.transactions.observations import (
    native_readers_match,
    read_graph_observation,
)
from branespace.data_layer.transactions.query_parts import statement
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_EVENT_SOURCE,
    CATALOG_EVENTS,
)
from branespace.kernel.ports.tools.catalog_operations import CatalogOperation

from .read import _rows
from .selections import _bind, _table

_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_FIELDS = {
    "history": _EVENT,
    "lineage": _EVENT,
    "parent": _EVENT,
    "brane": ("id", "brane_type", "source_event_id", "created_at"),
    "relation": ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version"),
    "participant": ("relation_id", "position", "role", "target_type", "target_id"),
    "adjacency": ("anchor_target_type", "anchor_target_id", "relation_type", "source_event_sequence",
                  "relation_id", "peer_role", "peer_target_type", "peer_target_id",
                  "relation_created_at", "source_event_id"),
}
_GRAPH_BOUND = 4096


def _identity(dialect):
    if dialect == "sqlite":
        return "json_extract(payload_json,'$.operation_id')"
    if dialect == "postgresql":
        return "(payload_json::jsonb->>'operation_id') COLLATE \"C\""
    native = import_module(f"branespace.data_layer.{dialect}.database.event_queries")
    return native.identity_key("operation_id")


def _catalog_query(identities, dialect, *, revision=None):
    parameters = {f"cg_id{i}": value for i, value in enumerate(identities)}
    events, participants = _table(dialect, "events"), _table(dialect, "relation_participants")
    if revision is None:
        requested = " UNION ALL ".join(
            "SELECT " + _bind(dialect, f"cg_id{i}") + (" FROM dual" if dialect == "oracle" else "")
            for i in range(len(identities)))
        ctes = ["cg_requested(operation_id) AS (" + requested + ")"]
    else:
        parameters["cg_revision"] = revision
        ctes = [f"cg_history AS (SELECT * FROM {events} WHERE sequence={_bind(dialect, 'cg_revision')})",
                "cg_requested(operation_id) AS (SELECT " + _identity(dialect) + " FROM cg_history)"]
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
        predicate = native.identity_match("operation_id", "cg_identity").replace(
            _bind(dialect, "cg_identity"), "requested.operation_id")
    bound = 3 * (len(identities) if revision is None else 1) + 1
    lineage = ("SELECT " + (f"TOP ({bound}) " if dialect == "sqlserver" else "") +
        f"events.* FROM cg_requested requested CROSS JOIN {events} "
        f"WHERE event_type IN ({kinds}) AND ({predicate}) ORDER BY sequence")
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
    if dialect == "sqlite":
        queries["adjacency"] = ("SELECT *,ROW_NUMBER() OVER (ORDER BY relation_id,anchor_target_type,"
            "anchor_target_id,peer_role,peer_target_type,peer_target_id) AS ordinal "
            f"FROM relation_adjacency WHERE relation_id IN ({ids})")
    # Preserve SQLite's schema-sensitive reconstruction witness without another
    # driver call; explicit closed columns otherwise hide added event columns.
    metadata = (["(SELECT schema_version FROM pragma_schema_version) AS cg_schema_version"]
                if dialect == "sqlite" else [])
    parts = [(ctes, [], metadata, [], parameters)]
    if revision is not None:
        queries["history"] = None  # Already defined before the identity locator.
    for kind, query in queries.items():
        name, alias = "cg_" + kind, "v_" + kind
        key = "relation_id" if kind in ("participant", "adjacency") else "id"
        position = "position" if kind == "participant" else "ordinal" if kind == "adjacency" else "0"
        parts.append((
            [] if query is None else [name + " AS (" + query + ")"],
            [f"SELECT '{name}' AS record_role,{key} AS record_key,{position} AS record_position FROM {name}"],
            [f"{alias}.{field} AS {name}_{field}" for field in _FIELDS[kind]],
            [f"LEFT JOIN {name} {alias} ON k.record_role='{name}' AND {alias}.{key}=k.record_key" +
             (f" AND {alias}.{position}=k.record_position" if position != "0" else "")],
            {},
        ))
    maximum = _GRAPH_BOUND + bound + (revision is not None)
    sql, parameters = statement(parts, dialect=dialect, maximum_rows=maximum)
    return sql, parameters, maximum, queries


def _acquire(connection, identities, dialect, *, revision=None):
    sql, parameters, maximum, queries = _catalog_query(identities, dialect, revision=revision)
    rows = _rows(connection, sql, parameters, dialect)
    if len(rows) > maximum:
        return None
    groups = {kind: [] for kind in queries}
    for row in rows:
        kind = row["record_role"].removeprefix("cg_")
        groups[kind].append({field: row[f"cg_{kind}_{field}"] for field in _FIELDS[kind]})
    if sum(len(rows) for kind, rows in groups.items() if kind not in ("history", "lineage")) > _GRAPH_BOUND:
        return None
    if dialect == "sqlite":
        groups["schema_version"] = tuple({row["cg_schema_version"] for row in rows})
    return groups


def read_catalog_batch(store, identities, *, dialect, memo=None):
    requested = tuple(dict.fromkeys(identities))
    graph = _acquire(store._connection, requested, dialect)
    if graph is None:
        return NotImplemented
    return _decode_catalog_batch(store, identities, graph, dialect=dialect, memo=memo)


def read_historical_catalog(store, revision, *, dialect, implementations, event_decoder, memo=None):
    owners = (store, store._events, store._branes, store._relations)
    if not native_readers_match(owners, implementations, store._connection):
        return NotImplemented

    def read():
        graph = _acquire(store._connection, (), dialect, revision=revision)
        if graph is None:
            return NotImplemented
        if len(graph["history"]) != 1:
            raise ValueError
        event = event_decoder(graph["history"][0])
        if (event.source, event.event_type) != (CATALOG_EVENT_SOURCE, CATALOG_EVENTS[2]):
            raise ValueError
        identity = event.payload["operation_id"]
        require_correlation_id(identity)
        current, = _decode_catalog_batch(store, (identity,), graph, dialect=dialect, memo=memo)
        if current is None or current.state != "observed" or current.terminal_fact != event.payload:
            raise ValueError
        return current

    return read_graph_observation(store, ("historical_catalog", revision), read,
        participant="catalog_operations", implementations=implementations)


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
        members[row["relation_id"]].append(RelationParticipant(
            **{name: value for name, value in row.items() if name != "relation_id"}))
    relations = {}
    for row in sorted(graph["relation"], key=lambda row: (row["created_at"], row["id"])):
        relation = Relation(**row, participants=tuple(members[row["id"]]))
        relations[relation.id] = relation
        for target in {part.target_id for part in relation.participants if part.target_type == "brane"}:
            related[target].append(relation)
    for row in graph.get("adjacency", ()):
        adjacency[row["relation_id"]].append(tuple(row[name] for name in _FIELDS["adjacency"]))
    def reconstruct(identity):
        current, first, expected = store._replay_lineage(identity, lineages[identity], parents=parents)
        options = ({"read_related": lambda identity=identity: related[identity],
                    "read_adjacency": lambda identity=identity: adjacency[identity]}
                   if dialect == "sqlite" else {"related": related[identity]})
        return store._validated_snapshot(current, first, expected,
            branes.get(identity), relations.get(identity), **options)
    if memo is not None:
        # Preserve SQLite's existing bounded pure reconstruction reuse. These
        # witnesses contain every freshly acquired dependency, never authority.
        observations = []
        for identity in identities:
            lineage = lineages[identity]
            selected_relations = {item.id for item in related[identity]} | {identity}
            value = ({} if not lineage else parse_bounded_json(
                lineage[0]["payload_json"], maximum_bytes=32_768)["record"])
            selected_parents = {value.get("connection_revision"), value.get("grant_event_revision")}
            selected = {
                "lineage": lineage,
                "parent": [row for row in graph["parent"] if row["sequence"] in selected_parents],
                "brane": [row for row in graph["brane"] if row["id"] == identity],
                "relation": [row for row in graph["relation"] if row["id"] in selected_relations],
                "participant": [row for row in graph["participant"] if row["relation_id"] in selected_relations],
                "adjacency": [row for row in graph["adjacency"] if row["relation_id"] == identity],
            }
            groups = [("schema_version", (graph["schema_version"],))]
            for kind, rows in selected.items():
                columns = tuple(rows[0].keys()) if rows else ()
                groups.append(((kind, columns), tuple(sorted(
                    (tuple(row[name] for name in columns) for row in rows), key=repr))))
            observations.append((identity, groups))
        return memo._read_observed_batch(key=(identities[0], type(store)._get_batch_snapshot),
            observations=observations, reconstruct=reconstruct,
            retain=lambda result: type(result) is CatalogOperation)
    result = {identity: reconstruct(identity) for identity in requested}
    return tuple(result[identity] for identity in identities)
