"""Custom remote source graph acquisition, publication and evidence checks.

Only inert rows are packed. The ordinary source, connection and relation
validators still decide whether those rows describe an admissible source.
"""

from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID, uuid5

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import packed_rows, unpack
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.observations import native_readers_match
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.domain.substrate.connections import CONNECTION_CREATED_EVENT_TYPE
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.remote.sources import (
    CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
    REMOTE_SOURCE_CONNECTION_RELATION,
    REMOTE_SOURCE_EVENT_SOURCE,
    replay_remote_source_event,
)
from branespace.kernel.ports.tools.remote_sources import (
    RemoteSourceCompareAndSetError,
    RemoteSourcePersistenceError,
)

from .current import source_head, validate_source_current
from .input_query import INPUT_COLUMNS, _bounded

_EVENT = ("id", "sequence", "event_type", "actor_id", "source", "payload_json", "created_at")
_SETS = (
    ("projection", INPUT_COLUMNS["input_source_projection"], 1),
    ("heads", _EVENT, 4),
    ("first", _EVENT, 1),
    ("relation_event", _EVENT, 1),
    ("connection_creation", _EVENT, 2),
    ("brane", INPUT_COLUMNS["input_branes"], 1),
    ("relation", INPUT_COLUMNS["input_relations"], 1),
    ("participants", INPUT_COLUMNS["input_participants"], 3),
    ("adjacency", INPUT_COLUMNS["input_adjacency"], 3),
)


@dataclass(frozen=True, slots=True)
class SourceGraphFacts:
    source: object
    head_rows: tuple


@lru_cache(maxsize=5)
def source_graph_parts(dialect):
    native = _Native(dialect)
    bind, table = native.bind, native.table
    identity, relation = bind("source_identity"), bind("source_relation")
    events = table("events")
    queries = {
        "projection": "SELECT * FROM "
        + table("agent_tool_remote_sources")
        + " WHERE source_brane_id="
        + identity,
        # Use the ordinary indexed identity without further source/actor filters:
        # every indexed match must reach the unchanged canonical validator.
        "heads": _bounded(
            "SELECT * FROM "
            + events
            + " WHERE remote_source_id="
            + identity
            + " ORDER BY sequence DESC",
            4,
            dialect,
        ),
        "first": _bounded(
            "SELECT * FROM "
            + events
            + " WHERE remote_source_id="
            + identity
            + " ORDER BY sequence",
            1,
            dialect,
        ),
        "relation_event": "SELECT * FROM "
        + events
        + " WHERE id IN (SELECT relation_event_id FROM source_graph_projection)",
        "connection_creation": _bounded(
            "SELECT * FROM "
            + events
            + " WHERE oauth_connection_id IN (SELECT connection_id FROM source_graph_projection)"
            + " AND event_type="
            + bind("source_connection_created")
            + " ORDER BY sequence",
            2,
            dialect,
        ),
        "brane": "SELECT * FROM " + table("branes") + " WHERE id=" + identity,
        "relation": "SELECT * FROM " + table("relations") + " WHERE id=" + relation,
        "participants": _bounded(
            "SELECT * FROM "
            + table("relation_participants")
            + " WHERE relation_id="
            + relation
            + " ORDER BY position",
            3,
            dialect,
        ),
    }
    if dialect == "sqlite":
        queries["adjacency"] = _bounded(
            "SELECT * FROM relation_adjacency WHERE relation_id=" + relation + " ORDER BY rowid",
            3,
            dialect,
        )
    ctes = ["source_graph_" + name + " AS (" + query + ")" for name, query in queries.items()]
    columns = [
        packed_rows(
            tuple(
                (
                    field,
                    "SUBSTR(v." + field + ",1)"
                    if dialect == "oracle" and field == "content_json"
                    else "v." + field,
                )
                for field in fields
            ),
            "source_graph_" + name + " v",
            "1=1",
            dialect=dialect,
        )
        + " AS "
        + name
        + "_rows"
        for name, fields, _ in _SETS
        if name in queries
    ]
    return tuple(ctes), tuple(columns)


@lru_cache(maxsize=5)
def source_graph_query(dialect):
    ctes, columns = source_graph_parts(dialect)
    return (
        "WITH "
        + ",".join(ctes)
        + " SELECT "
        + ",".join(columns)
        + (" FROM dual" if dialect == "oracle" else "")
    )


def source_graph_eligible(store, implementations):
    return command_implementations_current(SOURCE_GRAPH_PROGRAM) and native_readers_match(
        (store, store._events, store._branes, store._relations), implementations, store._connection
    )


def require_source_connection(store, source, connection):
    if (connection.connection_type_id, connection.connection_type_digest) != (
        source.content.payload["connection_type_id"],
        source.content.payload["connection_type_declaration_digest"],
    ) or store._connection_creation(source.connection_id).id != source.connection_created_event_id:
        raise RemoteSourcePersistenceError("remote_source_connection_mismatch")


def require_single_source_relation(store, source, relation):
    related = tuple(
        item
        for item in store._relations.list_relations_for_brane(source.source_brane_id)
        if item.relation_type == REMOTE_SOURCE_CONNECTION_RELATION
    )
    if related != (relation,):
        raise RemoteSourcePersistenceError("remote_source_relation_mismatch")


def require_projected_source_brane(self, source, first, *, _facts=None):
    brane = self._branes.get_brane(source.source_brane_id) if _facts is None else _facts["brane"]
    require_source_brane(brane, first)


def require_source_brane(brane, first):
    if brane is None or (brane.brane_type, brane.source_event_id) != (
        CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
        first,
    ):
        raise RemoteSourcePersistenceError("remote_source_brane_mismatch")


def require_source_relation(source, event_id, relation):
    if relation is None or (
        relation.relation_type,
        relation.participants,
        relation.source_event_id,
        relation.weight,
        relation.schema_version,
    ) != (REMOTE_SOURCE_CONNECTION_RELATION, source.relation_participants, event_id, 1.0, 1):
        raise RemoteSourcePersistenceError("remote_source_relation_mismatch")


def audited_source(store, source_brane_id, row, current, first, latest, relation_event):
    if current is None:
        if row is not None or store._branes.get_brane(source_brane_id) is not None:
            raise RemoteSourcePersistenceError("remote_source_lineage_missing")
        return None
    store._require_brane(current, first)
    store._require_relation(current, relation_event, audit=True)
    if row is None or dict(row) != store._projection(current, latest, relation_event):
        raise RemoteSourcePersistenceError("remote_source_projection_mismatch")
    return current


def require_source_page(limit, after_source_id):
    if type(limit) is not int or not 1 <= limit <= 257:
        raise ValueError
    if after_source_id is not None and (
        type(after_source_id) is not str or not 1 <= len(after_source_id) <= 255
    ):
        raise ValueError


def replay_source_stream(store, source_brane_id, cursor, decode_event):
    current = first = latest = relation_event = None
    for row in cursor:
        event = decode_event(row)
        if (event.source, event.actor_id) != (
            REMOTE_SOURCE_EVENT_SOURCE,
            "local.node.operator",
        ):
            raise RemoteSourcePersistenceError("remote_source_lineage_invalid")
        replacement = replay_source_row(current, source_brane_id, event, row)
        connection_event = store._connection_creation(replacement.connection_id)
        require_source_history_parent(replacement, event, connection_event)
        if current is None or current.relation_digest != replacement.relation_digest:
            relation_event = event.id
        current, latest = (replacement, event.id)
        if first is None:
            first = event.id
    return (current, first, latest, relation_event)


def replay_source_row(current, source_brane_id, event, row):
    replacement = replay_remote_source_event(
        current,
        event.event_type,
        parse_bounded_json(row["payload_json"], maximum_bytes=16_384),
    )
    if replacement.source_brane_id != source_brane_id:
        raise RemoteSourcePersistenceError("remote_source_lineage_invalid")
    return replacement


def require_source_history_parent(replacement, event, connection_event):
    if (
        connection_event.id != replacement.connection_created_event_id
        or connection_event.sequence >= event.sequence
    ):
        raise RemoteSourcePersistenceError("remote_source_connection_lineage_invalid")


def _one(rows, *, optional=False):
    if optional and not rows:
        return None
    if len(rows) != 1:
        raise RemoteSourcePersistenceError("remote_source_current_evidence_invalid")
    return rows[0]


def source_graph_parameters(identity):
    return {
        "source_identity": identity,
        "source_relation": str(uuid5(UUID(identity), REMOTE_SOURCE_CONNECTION_RELATION)),
        "source_connection_created": CONNECTION_CREATED_EVENT_TYPE,
    }


def _records(store, identity, dialect):
    result = _read(
        store._connection,
        source_graph_query(dialect),
        source_graph_parameters(identity),
        dialect=dialect,
        bound=1,
    )
    return source_graph_groups(_one(result), dialect)


def source_graph_groups(raw, dialect):
    groups = {}
    for name, fields, maximum in _SETS:
        rows = [] if name == "adjacency" and dialect != "sqlite" else unpack(raw[name + "_rows"])
        if len(rows) > maximum or any(set(row) != set(fields) for row in rows):
            raise RemoteSourcePersistenceError("remote_source_current_evidence_invalid")
        # SQL aggregate order is not an ordering guarantee. Preserve the scalar
        # readers' exact event and participant order explicitly after unpacking.
        if name in {"heads", "first", "connection_creation"}:
            rows.sort(key=lambda row: row["sequence"], reverse=name == "heads")
        elif name == "participants":
            rows.sort(key=lambda row: row["position"])
        groups[name] = rows
    return groups


def _result(value, groups, with_head):
    if not with_head:
        return value
    fields = INPUT_COLUMNS["input_source_projection"]
    row = _one(groups["projection"], optional=True)
    source = tuple(None if row is None else row[name] for name in fields)
    heads = groups["heads"] or [{name: None for name in _EVENT}]
    rows = tuple(source + tuple(head[name] for name in _EVENT) for head in heads)
    if any(type(value) not in (type(None), str, int, bytes) for row in rows for value in row):
        raise RemoteSourcePersistenceError("remote_source_current_evidence_invalid")
    return SourceGraphFacts(value, rows)


def read_source_graph(store, identity, *, dialect, event, with_head=False):
    groups = _records(store, identity, dialect)
    return decode_source_graph(store, identity, groups, event=event, with_head=with_head)


def decode_source_graph(store, identity, groups, *, event, with_head):
    row = _one(groups["projection"], optional=True)
    heads = tuple(event(value) for value in groups["heads"])
    current = source_head(heads)
    brane_row = _one(groups["brane"], optional=True)
    brane = None if brane_row is None else Brane(**brane_row)
    if current is None:
        if row is not None or brane is not None:
            raise RemoteSourcePersistenceError("remote_source_lineage_missing")
        return _result(None, groups, with_head)
    if row is None:
        raise RemoteSourcePersistenceError("remote_source_projection_mismatch")
    first = event(_one(groups["first"]))
    relation_row = _one(groups["relation_event"], optional=True)
    relation_event = None if relation_row is None else event(relation_row)
    current = validate_source_current(
        identity,
        row,
        heads,
        first,
        relation_event,
        store._connection_creation(current.connection_id, _rows=groups["connection_creation"]),
    )
    relation_row = _one(groups["relation"], optional=True)
    relation = (
        None
        if relation_row is None
        else Relation(
            **relation_row,
            participants=tuple(
                RelationParticipant(
                    **{name: value for name, value in participant.items() if name != "relation_id"}
                )
                for participant in groups["participants"]
            ),
        )
    )
    facts = {
        "brane": brane,
        "relation": relation,
        "relation_event": relation_event,
        "adjacency": tuple(
            tuple(row[name] for name in INPUT_COLUMNS["input_adjacency"])
            for row in groups["adjacency"]
        ),
    }
    store._require_brane(current, first.id, _facts=facts)
    store._require_relation(current, relation_event.id, _facts=facts)
    return _result(current, groups, with_head)


def _publish_new_source(store, source, event_type, payload):
    """Apply the validated creation event within the native source mutation."""
    if store.get(source.source_brane_id) is not None:
        raise RemoteSourceCompareAndSetError("remote_source_identity_reused")
    store._require_active_connection(source)
    event = store._events.append(
        event_type=event_type,
        source=REMOTE_SOURCE_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=payload,
    )
    store._branes.create_brane(
        brane_id=source.source_brane_id,
        brane_type=CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
        source_event_id=event.id,
    )
    store._write_relation(source, event.id)
    store._write_projection(source, event.id)
    return store._readback(source)


def _publish_source_replacement(store, expected, replacement, event_type, payload):
    """Apply the validated transition within the native source mutation."""
    if store.get(expected.source_brane_id) != expected:
        raise RemoteSourceCompareAndSetError("remote_source_compare_and_set_lost")
    if replacement.state == "active":
        store._require_active_connection(replacement)
    event = store._events.append(
        event_type=event_type,
        source=REMOTE_SOURCE_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=payload,
    )
    if replacement.relation_digest != expected.relation_digest:
        store._write_relation(replacement, event.id)
    store._write_projection(replacement, event.id)
    return store._readback(replacement)


def source_readback(self, source):
    if self.get(source.source_brane_id) != source:
        raise RemoteSourcePersistenceError("remote_source_readback_uncertain")
    return source


def _rebuild_source(store, source_brane_id):
    """Restore both projections from native lineage within the caller's mutation."""
    current, first, latest, relation_event = store._lineage(source_brane_id)
    if current is None:
        raise RemoteSourcePersistenceError("remote_source_lineage_missing")
    if store._branes.get_brane(source_brane_id) is None:
        store._branes.create_brane(
            brane_id=source_brane_id,
            brane_type=CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
            source_event_id=first,
        )
    else:
        store._require_brane(current, first)
    store._write_relation(current, relation_event)
    store._write_projection(current, latest)
    store._require_relation(current, relation_event, audit=True)
    return store._readback(current)


SOURCE_GRAPH_PROGRAM = capture_command_implementations(globals())
