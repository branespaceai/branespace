"""Acquire the selected model input edge, generation and canonical use in one snapshot."""

from branespace.data_layer.agent_custody.context_journal import operation_link
from branespace.data_layer.agent_custody.context_journal.progress_reads import _eligible
from branespace.data_layer.agent_custody.currentness.parents import _read
from branespace.data_layer.agent_custody.graph_sets.rowsets import event_decoder
from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.data_layer.transactions.canonical_commands import capture_command_implementations
from branespace.data_layer.transactions.phase import StorageObservationPhase
from branespace.data_layer.transactions.query_parts import statement
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_GENERATION_USED,
    CONTEXT_OPERATION_STARTED,
    CONTEXT_UNIT_RECORDED,
    GENERATION_MODEL_INPUT,
)
from branespace.kernel.domain.substrate.branes import (
    Brane,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.ports.models.context_journal import RecordedGenerationUse

_BRANE = ("id", "brane_type", "source_event_id", "created_at")
_BOUND = 12


def read_generation_use(session, terminal_id, invocation_id, *, dialect):
    session.require_coherent_read()
    phase = session.transactions._storage_phase
    if (type(phase) is not StorageObservationPhase or phase.session is not session
            or type(terminal_id) is not str or type(invocation_id) is not str
            or _eligible(session, dialect, phase.observation.history, _IMPLEMENTATIONS) is None):
        return NotImplemented
    native = _Native(dialect)
    parts = _parts(native, terminal_id, invocation_id)
    sql, parameters = statement(parts, dialect=dialect, maximum_rows=_BOUND)
    cut = phase.read_checkpoint(phase.scope)
    rows = _read(session._connection, sql, parameters, dialect=dialect, bound=_BOUND + 1)
    phase.require_read_unchanged(phase.scope, cut)
    if len(rows) > _BOUND:
        return NotImplemented
    decode = event_decoder(dialect)

    def fields(row, prefix, names):
        return {name: row[prefix + name] for name in names}

    members = sorted((row for row in rows if row["record_role"] == "operation_link"),
                     key=lambda row: row["record_position"])
    link = generation = link_source = generation_source = None
    if members:
        # The ordinary decoder diagnoses competing, truncated or dangling edges.
        if (len(members) != 2 or len({r["link_id"] for r in members}) != 1
                or any(r["member_position"] is None for r in members)):
            return NotImplemented
        first = members[0]
        if any(first[key] is None for key in ("link_id", "generation_id", "link_event_id", "creation_id")):
            return NotImplemented
        link = Relation(**fields(first, "link_", operation_link._HEADER), participants=tuple(
            RelationParticipant(**fields(row, "member_", operation_link._MEMBER)) for row in members))
        generation = Brane(**fields(first, "generation_", _BRANE))
        link_source = decode(fields(first, "link_event_", operation_link._EVENT))
        generation_source = decode(fields(first, "creation_", operation_link._EVENT))

    def events(role):
        return tuple(decode(fields(row, "fact_", operation_link._EVENT)) for row in sorted(
            (row for row in rows if row["record_role"] == role), key=lambda row: row["record_position"]))

    return RecordedGenerationUse(link, generation, link_source, generation_source,
        events("generation_use"), events("generation_lifecycle"),
        any(row["record_role"] == "generation_legacy" for row in rows))


def _parts(native, terminal_id, invocation_id):
    dialect, bind, table = native.dialect, native.bind, native.table

    def bounded(sql, count):
        if dialect == "sqlserver":
            return sql.replace("SELECT ", f"SELECT TOP ({count}) ", 1)
        return sql + (f" FETCH FIRST {count} ROWS ONLY" if dialect == "oracle" else f" LIMIT {count}")

    link = operation_link.query_part(terminal_id, dialect=dialect, table=table, bind=bind, bounded=bounded,
                                     target_type=RelationTargetType.EVENT, relation_type=GENERATION_MODEL_INPUT)
    link[2].extend(f"g.{name} AS generation_{name}" for name in _BRANE)
    link[2].extend(f"ge.{name} AS creation_{name}" for name in operation_link._EVENT)
    link[3].extend((f"LEFT JOIN {table('branes')} g ON om.position=1 AND om.target_type='brane' AND g.id=om.target_id",
                    f"LEFT JOIN {table('events')} ge ON ge.id=g.source_event_id"))
    events = table("events")
    use = bounded(f"SELECT e.id,e.sequence,{native.identity('operation_id')} AS operation_id FROM {events} e "
                  f"WHERE e.event_type={bind('use_kind')} AND ({native.match('invocation_id', value=bind('inv'))}) "
                  "ORDER BY e.sequence", 2)
    correlation = native.match("operation_id", value=("+" if dialect == "sqlite" else "") + "u.operation_id")
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    linked_events = f" FROM generation_uses u {join} {events} e ON ({correlation}) WHERE "
    lifecycle = bounded("SELECT e.id,e.sequence" + linked_events
                        + f"e.event_type IN ({bind('start_kind')},{bind('publication_kind')}) ORDER BY e.sequence", 3)
    legacy = bounded("SELECT e.id,e.sequence" + linked_events
                     + f"e.event_type={bind('unit_kind')} ORDER BY e.sequence", 1)
    names = (("generation_use", "generation_uses"), ("generation_lifecycle", "generation_lifecycles"),
             ("generation_legacy", "generation_legacy_units"))
    return (link, ([f"generation_uses AS ({use})", f"generation_lifecycles AS ({lifecycle})",
                    f"generation_legacy_units AS ({legacy})"],
            [f"SELECT '{role}' AS record_role,id AS record_key,sequence AS record_position FROM {source}"
             for role, source in names],
            [f"f.{name} AS fact_{name}" for name in operation_link._EVENT],
            [f"LEFT JOIN {events} f ON k.record_role IN ('generation_use','generation_lifecycle') "
             "AND f.id=k.record_key"],
            dict(inv=invocation_id, use_kind=CONTEXT_GENERATION_USED, start_kind=CONTEXT_OPERATION_STARTED,
                 publication_kind=CONTEXT_GENERATION_PUBLISHED, unit_kind=CONTEXT_UNIT_RECORDED)))


_IMPLEMENTATIONS = capture_command_implementations(globals())
