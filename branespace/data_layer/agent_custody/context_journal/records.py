"""One indexed metadata window for canonical Context changes on every engine."""

from branespace.data_layer.agent_custody.currentness.parents import _read
from branespace.data_layer.agent_custody.graph_sets.rowsets import packed_rows, unpack
from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_OPERATION_STARTED,
)
from branespace.kernel.domain.model_context.record_deltas import (
    CHECKPOINT_INTERVAL,
    require_generation_record,
)
from branespace.kernel.domain.substrate.events import require_non_empty


def read_record_window(connection, *, namespace, event_type, before_sequence, dialect, decode):
    if event_type not in (
        CONTEXT_GENERATION_PUBLISHED,
        "kernel.conversation.turn.context_selected",
    ):
        raise ValueError("Context record kind is invalid.")
    require_non_empty("namespace", namespace)
    if before_sequence is not None and (
        type(before_sequence) is not int or not 0 < before_sequence < 2**63
    ):
        raise ValueError("Context record sequence is invalid.")
    native = _Native(dialect)
    bind = native.bind
    parameters = {"record_namespace": namespace, "record_type": event_type}
    before = None
    if before_sequence is not None:
        parameters["record_before"] = before_sequence
        before = bind("record_before")
    query = window_select(native, bind("record_type"), bind("record_namespace"), before)
    limit = CHECKPOINT_INTERVAL + 1
    if event_type != CONTEXT_GENERATION_PUBLISHED:
        return tuple(decode(row) for row in _read(connection, query, parameters, dialect=dialect, bound=limit))
    parameters["record_start"] = CONTEXT_OPERATION_STARTED
    ctes, packed = generation_window_parts(native, query, bind("record_start"), bind("record_type"))
    sql = "WITH " + ",".join(ctes) + " SELECT p.*," + packed + " AS operation_facts FROM record_window p ORDER BY p.sequence DESC"
    return generation_window(_read(connection, sql, parameters, dialect=dialect, bound=limit), decode)


def window_select(native, kind, namespace, before):
    """The exact descending checkpoint window, usable with a bound key or a selected event."""
    predicate = native.match("parent_operation_id", value=namespace)
    if before is not None:
        predicate += " AND e.sequence<=" + before
    dialect = native.dialect
    limit = CHECKPOINT_INTERVAL + 1
    query = (
        f"SELECT e.* FROM {native.table('events')} e WHERE e.event_type={kind} "
        f"AND ({predicate}) ORDER BY e.sequence DESC"
    )
    query += (
        f" OFFSET 0 ROWS FETCH NEXT {limit} ROWS ONLY"
        if dialect == "sqlserver"
        else f" FETCH FIRST {limit} ROWS ONLY"
        if dialect == "oracle"
        else f" LIMIT {limit}"
    )
    return query


def generation_window_parts(native, query, start_type, publication_type):
    dialect = native.dialect
    # Both operation and generation selectors participate: a foreign operation
    # carrying this generation ID must not disappear behind the expected ID.
    fields = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
    operation = native.identity("operation_id").replace("e.payload_json", "p.payload_json")
    generation = native.identity("generation_id").replace("e.payload_json", "p.payload_json")
    selectors = (("operation_id", operation), ("generation_id", generation))
    # The bounded window must drive SQLite's identity lookups. Reordering this
    # join can scan every publication even when only one generation is selected.
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    ids = " UNION ".join(
        f"SELECT p.id AS record_id,e.id AS evidence_id FROM record_window p "
        f"{join} {native.table('events')} e ON ({native.match(key, value=value)}) "
        f"WHERE e.event_type IN ({start_type},{publication_type})"
        for key, value in selectors
    )
    evidence = (
        "record_evidence AS (SELECT i.record_id,e.*,ROW_NUMBER() OVER "
        "(PARTITION BY i.record_id ORDER BY e.sequence) AS ordinal FROM record_evidence_ids i "
        f"{join} {native.table('events')} e ON e.id=i.evidence_id)"
    )
    packed = packed_rows(
        tuple((name, "f." + name) for name in fields),
        "record_evidence f",
        "f.record_id=p.id AND f.ordinal<=3",
        dialect=dialect,
    )
    return [f"record_window AS ({query})", f"record_evidence_ids AS ({ids})", evidence], packed


def generation_window(rows, decode):
    result = []
    for row in rows:
        event = decode(row)
        require_generation_record(
            event, tuple(decode(fact) for fact in unpack(row["operation_facts"]))
        )
        result.append(event)
    return tuple(result)


def publication_window_part(dialect, namespace):
    native = _Native(dialect)
    kind = native.bind("record_type")
    query = window_select(native, kind, native.bind("record_namespace"), None)
    ctes, packed = generation_window_parts(native, query, native.bind("record_start"), kind)
    fields = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
    return (ctes,
            ["SELECT 'publication_window' AS record_role,id AS record_key,sequence AS record_position FROM record_window"],
            [*(f"p.{name} AS window_{name}" for name in fields), packed + " AS window_operation_facts"],
            ["LEFT JOIN record_window p ON k.record_role='publication_window' AND p.id=k.record_key"],
            dict(record_namespace=namespace, record_start=CONTEXT_OPERATION_STARTED,
                 record_type=CONTEXT_GENERATION_PUBLISHED))
