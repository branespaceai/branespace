"""One writer read of an answer's dispatch, context selection and actual generation use."""

from branespace.data_layer.common.agent_custody.context_journal import generation_use, records
from branespace.data_layer.common.agent_custody.context_journal.operation_link import _EVENT
from branespace.data_layer.common.agent_custody.context_journal.progress_reads import _eligible
from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.graph_sets.read import remember_target_types
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.agent_custody.turns.records import event_text
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.model_context.persistence import CONTEXT_GENERATION_PUBLISHED
from branespace.kernel.domain.model_context.record_deltas import CHECKPOINT_INTERVAL
from branespace.kernel.domain.substrate.branes import Brane
from branespace.kernel.ports.models.context_journal import TurnAnswerInputs


def _answer_part(native, turn_id, conversation_id):
    dialect, bind, table = native.dialect, native.bind, native.table("events")
    kinds = f"{bind('answer_dispatch')},{bind('answer_selection')}"
    turn = (
        f"SELECT e.id,e.sequence,e.event_type FROM {table} e WHERE e.event_type IN ({kinds}) "
        f"AND ({native.match('turn_id', value=bind('answer_turn'))}) ORDER BY e.sequence"
    )
    turn += (
        " OFFSET 0 ROWS FETCH NEXT 257 ROWS ONLY"
        if dialect == "sqlserver"
        else " FETCH FIRST 257 ROWS ONLY"
        if dialect == "oracle"
        else " LIMIT 257"
    )
    selection = records.window_select(
        native,
        bind("answer_selection"),
        bind("answer_conversation"),
        f"(SELECT MAX(sequence) FROM answer_turn WHERE event_type={bind('answer_selection')})",
    )
    # A generation namespace is a sha256 digest. The UUID selector used for
    # graph identities would discard it on the server adapters.
    namespace = event_text(dialect, "parent_operation_id", value="e.payload_json")
    publication = (
        f"SELECT e.sequence,{namespace} AS namespace_id FROM generation_lifecycles l "
        f"JOIN {table} e ON e.id=l.id WHERE e.event_type={bind('publication_kind')}"
    )
    window = records.window_select(
        native,
        bind("publication_kind"),
        "(SELECT MAX(namespace_id) FROM answer_publication)",
        "(SELECT MAX(sequence) FROM answer_publication)",
    )
    ancestry, packed = records.generation_window_parts(
        native, window, bind("start_kind"), bind("publication_kind")
    )
    # The output graph will link these existing branes. Select their actual
    # rows here so its writer does not look up the same sources a second time.
    targets = (
        f"SELECT b.* FROM {native.table('branes')} b WHERE b.id IN "
        f"({bind('answer_turn')},{bind('answer_conversation')}) OR b.id IN "
        f"(SELECT submitted_message_id FROM {native.table('conversation_agent_turns')} "
        f"WHERE turn_id={bind('answer_turn')} AND conversation_id={bind('answer_conversation')})"
    )
    ctes = [
        f"answer_turn AS ({turn})",
        f"answer_selection_rows AS ({selection})",
        f"answer_publication AS ({publication})",
        f"answer_targets AS ({targets})",
        *ancestry,
    ]
    # Keep the packed canonical start/publication pairs local to their record.
    # Other owners carry only the event key and sequence through the UNION.
    keys = [
        f"SELECT '{role}' AS record_role,id AS record_key,sequence AS record_position FROM {source}"
        for role, source in (
            ("answer_turn", "answer_turn"),
            ("answer_selection", "answer_selection_rows"),
            ("answer_generation", "record_window"),
        )
    ]
    keys.append(
        "SELECT 'answer_target' AS record_role,id AS record_key,0 AS record_position FROM answer_targets"
    )
    joins = [
        f"LEFT JOIN {table} ev ON k.record_role IN ('answer_turn','answer_selection','answer_generation') "
        "AND ev.id=k.record_key",
        "LEFT JOIN record_window p ON k.record_role='answer_generation' AND p.id=k.record_key",
        "LEFT JOIN answer_targets atg ON k.record_role='answer_target' AND atg.id=k.record_key",
    ]
    fields = [f"ev.{name} AS answer_{name}" for name in _EVENT]
    fields.extend(f"atg.{name} AS answer_target_{name}" for name in Brane.__dataclass_fields__)
    fields.append(
        "CASE WHEN k.record_role='answer_generation' THEN "
        + packed
        + " END AS answer_operation_facts"
    )
    return (
        ctes,
        keys,
        fields,
        joins,
        dict(
            answer_conversation=conversation_id,
            answer_turn=turn_id,
            answer_selection=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
            answer_dispatch=AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
        ),
    )


class _AnswerRun:
    def __init__(self, session, dialect, parts, bound):
        self.connection, self.dialect, self.parts, self.bound = (
            session._connection,
            dialect,
            parts,
            bound,
        )
        self.rows = None

    def read(self, tables, select, names, parameters):
        from branespace.data_layer.common.agent_custody.terminal.run_events import _LIMIT
        from branespace.data_layer.common.agent_custody.terminal.validation import (
            model_window_part,
            split_model_window,
        )

        bound = self.bound + _LIMIT + 1
        part = model_window_part(tables, select, names, parameters)
        sql, values = statement(
            (*self.parts, part), dialect=self.dialect, maximum_rows=bound, independent_owners=True
        )
        rows = _read(self.connection, sql, values, dialect=self.dialect, bound=bound + 1)
        if len(rows) > bound:
            return []
        self.rows, lifecycle = split_model_window(rows, names)
        return lifecycle


def read_turn_answer_inputs(
    session,
    conversation_id,
    turn_id,
    terminal_id,
    invocation_id,
    *,
    dialect,
    dispatch=None,
    locator=None,
    history=None,
):
    session.require_coherent_read()
    phase = session.transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or phase.scope is None
        or not all(type(key) is str for key in (conversation_id, turn_id, terminal_id))
        or (
            type(invocation_id) is not str
            if locator is None
            else invocation_id is not None or dispatch is None
        )
        or _eligible(session, dialect, phase.observation.history, _IMPLEMENTATIONS) is None
    ):
        return NotImplemented
    cut, native = phase.read_checkpoint(phase.scope), _Native(dialect)
    parts = (
        *generation_use._parts(native, terminal_id, invocation_id),
        _answer_part(native, turn_id, conversation_id),
    )
    bound = generation_use._BOUND + 257 + 3 + 2 * (CHECKPOINT_INTERVAL + 1)
    if history is not None:
        from .answer_history import history_parts

        prior = history_parts(native, phase, *history)
        if prior is None:
            return NotImplemented
        parts += prior
        bound += len(history[0]) + 1
    receipt = None
    if dispatch is not None:
        from branespace.data_layer.common.transactions.canonical_commands.receipt_rows import (
            ReceiptRows,
        )

        receipt = ReceiptRows.select(session, dispatch[0], native, dispatch[1], dispatch[2])
        if receipt is None:
            return NotImplemented
        parts += (receipt.part(),)
        bound += 1
    if locator is None:
        sql, parameters = statement(
            parts, dialect=dialect, maximum_rows=bound, independent_owners=True
        )
        rows = _read(session._connection, sql, parameters, dialect=dialect, bound=bound + 1)
    else:
        from branespace.data_layer.common.agent_custody.terminal.validation import (
            read_selected_model_evidence,
        )

        owner = _AnswerRun(session, dialect, parts, bound)
        run = read_selected_model_evidence(session, locator, dialect, owner)
        if (
            run is NotImplemented
            or owner.rows is None
            or run.terminal_event is None
            or run.terminal_event.id != terminal_id
        ):
            return NotImplemented
        rows = owner.rows
    phase.require_read_unchanged(phase.scope, cut)
    if len(rows) > bound:
        return NotImplemented
    if history is not None:
        from .answer_history import retain_rows

        if not retain_rows(phase, history, rows):
            return NotImplemented
        rows = tuple(
            row
            for row in rows
            if row["record_role"] not in ("answer_prior_graph", "answer_prior_turn")
        )
    dispatch_record = None
    if receipt is not None:
        dispatch_record = receipt.decode(
            [row for row in rows if row["record_role"] == "idempotency_receipt"]
        )
        rows = tuple(row for row in rows if row["record_role"] != "idempotency_receipt")
    groups = {"answer_turn": [], "answer_selection": [], "answer_generation": []}
    usage, target_types = [], []
    for row in rows:
        if row["record_role"] == "answer_target":
            brane = Brane(
                **{name: row["answer_target_" + name] for name in Brane.__dataclass_fields__}
            )
            if brane.id != row["record_key"] or row["record_position"] != 0:
                return NotImplemented
            target_types.append((brane.id, brane.brane_type))
            continue
        target = groups.get(row["record_role"])
        if target is None:
            usage.append(row)
        else:
            event = {name: row["answer_" + name] for name in _EVENT}
            if row["record_key"] != event["id"] or row["record_position"] != event["sequence"]:
                return NotImplemented
            if row["record_role"] == "answer_generation":
                event["operation_facts"] = row["answer_operation_facts"]
            target.append(event)
    if (
        len(usage) > generation_use._BOUND
        or len(groups["answer_turn"]) > 256
        or any(
            len(groups[key]) > CHECKPOINT_INTERVAL + 1
            for key in ("answer_selection", "answer_generation")
        )
    ):
        return NotImplemented
    facts = generation_use.decode_generation_use(usage, dialect)
    if facts is NotImplemented:
        return NotImplemented
    decode = event_decoder(dialect)

    def ordered(key, reverse=True):
        return sorted(groups[key], key=lambda row: row["sequence"], reverse=reverse)

    publications = [e for e in facts.lifecycle if e.event_type == CONTEXT_GENERATION_PUBLISHED]
    window = None
    if facts.link is not None and len(publications) == 1 and "record" in publications[0].payload:
        window = records.generation_window(ordered("answer_generation"), decode)
    inputs = TurnAnswerInputs(
        tuple(decode(row) for row in ordered("answer_turn", reverse=False)),
        tuple(decode(row) for row in ordered("answer_selection")),
        facts,
        window,
    )
    remember_target_types(session, target_types)
    if locator is not None:
        return run, inputs, dispatch_record
    return inputs if receipt is None else (inputs, dispatch_record)


_IMPLEMENTATIONS = capture_command_implementations(globals())
