"""Complete lifecycle and child evidence for a bounded single-Move classification."""

from collections import defaultdict
from dataclasses import replace
from importlib import import_module
from uuid import UUID

from branespace.data_layer.common.agent_custody.graph_sets.events import event_window_parts
from branespace.data_layer.common.agent_custody.graph_sets.read import _equal, _rows
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.ports.substrate.events import EventReadWindow

_WINDOW = 16
_LIMIT = 128
_HEADER = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_MEMBER = ("position", "role", "target_type", "target_id")


def _original_relations(relations, connection, dialect):
    name = {"sqlite": "relations.store", "postgresql": "graph"}.get(dialect, "relations")
    module = import_module(f"branespace.data_layer.{dialect}.substrate.{name}")
    return (
        type(relations) is module._MODEL_RELATION_STORE
        and relations._connection is connection
        and all(
            getattr(getattr(relations, name), "__func__", None) is original
            for name, original in module._MODEL_RELATION_READERS
        )
    )


def _relation_cut(store):
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(getattr(store, "_transactions", None), "_storage_phase", None)
    if (
        type(phase) is StorageObservationPhase
        and phase.session.relations is store
        and store._connection is phase.session._connection
        and store._transactions is phase.session.transactions
        and not phase._repository_write_depth
        and (phase.scope is None or fixed_writer_reads_excluded(phase.session))
    ):
        return phase, phase._read_record_witness()
    return None


def model_relation_windows(store, selectors, dialect):
    """Return only absences already included in the current complete model graph."""
    from branespace.kernel.ports.substrate.relations import RelationTargetWindow

    phase = getattr(getattr(store, "_transactions", None), "_storage_phase", None)
    saved = getattr(phase, "_empty_model_edges", None)
    if (
        saved is None
        or type(selectors) is not tuple
        or not _original_relations(store, store._connection, dialect)
        or any(
            type(item) is not RelationTargetWindow
            or item.relation_types != (AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,)
            or (item.target_type, item.target_id) not in saved[1]
            for item in selectors
        )
        or _relation_cut(store) != saved[0]
    ):
        return NotImplemented
    return ((),) * len(selectors)


def model_run_candidates(
    connection,
    runtime,
    roots,
    child_types,
    *,
    relations,
    move_id,
    dialect,
    decode,
    parents=None,
    admission=None,
    parent_columns=(),
):
    """Select all roots, both sides of child correlation and the outer trace together.

    A full window, invalid child key or oversized result returns to the original
    paged acquisition. No event payload is coerced or unioned by the database.
    """
    if (
        type(runtime) is not tuple
        or type(roots) is not tuple
        or not runtime
        or not roots
        or len(runtime) + len(roots) > 16
        or not child_types
        or len(child_types) > 32
        or any(
            type(w) is not EventReadWindow or w.after_sequence is not None
            for w in (*runtime, *roots)
        )
    ):
        return NotImplemented
    if not _original_relations(relations, connection, dialect):
        return NotImplemented
    native = _Native(dialect)
    tables, parameters = event_window_parts(
        tuple(replace(window, limit=_WINDOW) for window in (*runtime, *roots)),
        dialect,
    )
    parameters["intent_kind"] = AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
    for index, kind in enumerate(child_types):
        parameters[f"child_kind_{index}"] = kind
    kinds = ",".join(native.bind(f"child_kind_{i}") for i in range(len(child_types)))
    intent, events = native.bind("intent_kind"), native.table("events")
    child_id = native.identity("child_model_invocation_id")
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    value = "+c.child_id" if dialect == "sqlite" else "c.child_id"
    tables.extend(
        (
            "run_roots AS (SELECT DISTINCT CASE WHEN window_index<"
            + str(len(runtime))
            + " THEN 0 ELSE 1 END AS part,sequence FROM event_windows)",
            f"child_ids AS (SELECT DISTINCT {child_id} AS child_id FROM run_roots r "
            f"{join} {events} e ON e.sequence=r.sequence WHERE r.part=1 AND e.event_type={intent})",
            "run_keys AS (SELECT part,sequence FROM run_roots UNION "
            f"SELECT 1,e.sequence FROM child_ids c {join} {events} e ON ("
            + native.match("child_model_invocation_id", value=value)
            + f") WHERE e.event_type={intent} UNION "
            f"SELECT 1,e.sequence FROM child_ids c {join} {events} e ON ("
            + native.match("invocation_id", value=value)
            + f") WHERE e.event_type IN ({kinds}))",
        )
    )
    # Candidate relations and canonical creations are independent. A missing
    # projection, or a projection naming an unrelated event, must stay visible.
    table = native.table
    parameters.update(run_move=move_id, relation_family=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE)
    dual = " FROM dual" if dialect == "oracle" else ""
    tables.extend(
        (
            f"targets AS (SELECT 'move' AS target_type,{native.bind('run_move')} AS target_id{dual} "
            f"UNION ALL SELECT 'event',e.id FROM run_keys k {join} {events} e ON e.sequence=k.sequence "
            "WHERE k.part=1)",
            f"linked AS (SELECT DISTINCT r.id,r.source_event_id FROM targets t {join} "
            f"{table('relation_participants')} p ON "
            + _equal("p.target_type", "t.target_type", dialect)
            + " AND "
            + _equal("p.target_id", "t.target_id", dialect)
            + f" {join} {table('relations')} r "
            "ON r.id=p.relation_id WHERE "
            + _equal("r.relation_type", native.bind("relation_family"), dialect)
            + ")",
            f"canonical AS (SELECT t.event_sequence AS seq FROM {table('agent_relation_targets')} t "
            f"WHERE t.target_id IN (SELECT target_id FROM targets) OR t.target_id='?')",
            "objects AS (SELECT part,sequence,NULL AS relation_id FROM run_keys UNION "
            f"SELECT 2,e.sequence,NULL FROM canonical c {join} {events} e ON e.sequence=c.seq "
            "WHERE e.event_type='kernel.relation.created' UNION "
            f"SELECT 2,e.sequence,NULL FROM linked l {join} {events} e ON e.id=l.source_event_id UNION "
            "SELECT 3,NULL,id FROM linked)",
        )
    )
    limit = (
        f" FETCH FIRST {_LIMIT + 1} ROWS ONLY"
        if dialect == "oracle"
        else ("" if dialect == "sqlserver" else f" LIMIT {_LIMIT + 1}")
    )
    top = f"TOP ({_LIMIT + 1}) " if dialect == "sqlserver" else ""
    columns = ",".join(
        [
            *(f"r.{name} AS edge_{name}" for name in _HEADER),
            *(f"p.{name} AS member_{name}" for name in _MEMBER),
        ]
    )
    objects = "objects"
    ancestry_fields = ancestry_join = ""
    if parents is not None:
        parent_query, parameters["job_id"] = parents
        tables.extend(
            (
                "parent_path AS (" + parent_query + ")",
                f"all_objects AS (SELECT * FROM objects UNION ALL SELECT 4,NULL,NULL{dual})",
            )
        )
        objects = "all_objects"
        ancestry_fields = "a.*,"
        ancestry_join = " LEFT JOIN parent_path a ON k.part=4"
    event_fields = "e.id,e.sequence,e.event_type,e.actor_id,e.source,e.payload_json,e.created_at"
    select = (
        f"SELECT {top}k.part,{ancestry_fields}{event_fields}," + columns + ","
        "CASE WHEN EXISTS (SELECT 1 FROM event_windows GROUP BY window_index HAVING COUNT(*)>="
        + str(_WINDOW)
        + f") THEN 1 ELSE 0 END AS full_window FROM {objects} k{ancestry_join} LEFT JOIN {events} e "
        f"ON e.sequence=k.sequence LEFT JOIN {table('relations')} r ON r.id=k.relation_id "
        f"LEFT JOIN {table('relation_participants')} p ON p.relation_id=r.id "
        "ORDER BY k.part,k.sequence,k.relation_id,p.position" + limit
    )
    cut = _relation_cut(relations)
    if admission is None:
        rows = _rows(connection, "WITH " + ",".join(tables) + " " + select, parameters, dialect)
    else:
        names = (
            "part",
            *parent_columns,
            "id",
            "sequence",
            "event_type",
            "actor_id",
            "source",
            "payload_json",
            "created_at",
            *("edge_" + name for name in _HEADER),
            *("member_" + name for name in _MEMBER),
            "full_window",
        )
        rows = admission.read(tables, select, names, parameters)
    if len(rows) > _LIMIT or rows and rows[0]["full_window"]:
        return NotImplemented
    groups = ([], [], [])
    parent_rows = []
    headers, members = {}, defaultdict(list)
    try:
        for row in rows:
            if row["part"] == 4:
                if row["job_id"] is not None:
                    parent_rows.append(row)
                continue
            if row["part"] == 3:
                identity = row["edge_id"]
                headers[identity] = {name: row["edge_" + name] for name in _HEADER}
                if row["member_position"] is not None:
                    members[identity].append(
                        RelationParticipant(**{name: row["member_" + name] for name in _MEMBER})
                    )
                continue
            event = decode(row)
            if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE:
                child = event.payload.get("child_model_invocation_id")
                # The indexed native selectors are exact for canonical UUIDs.
                if child is not None and (type(child) is not str or str(UUID(child)) != child):
                    return NotImplemented
            groups[row["part"]].append(event)
        edges = tuple(
            Relation(**headers[key], participants=tuple(members[key])) for key in sorted(headers)
        )
    except ValueError, TypeError, KeyError, EventValidationError:
        # Let the original reader classify malformed roots, children and edges
        # in the same order as the diagnostic path.
        return NotImplemented
    if cut is not None and not edges and _relation_cut(relations) == cut:
        targets = frozenset([("move", move_id), *(("event", event.id) for event in groups[1])])
        cut[0]._empty_model_edges = cut, targets
    result = tuple(groups[0]), tuple(groups[1]), (edges, tuple(groups[2]))
    return (parent_rows, result) if parents is not None else result
