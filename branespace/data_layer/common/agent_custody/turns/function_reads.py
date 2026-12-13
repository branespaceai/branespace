"""Acquire a function-tool turn's projection, graph and challenge together.

The concrete reader retains its existing snapshot and history owner. This is
the ordinary read path, with no retained authority or alternative getter path.
"""

from importlib import import_module

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.turns.graph import (
    MAXIMUM_GRAPH_ROWS,
    _Native,
    decode_turn_graph,
    turn_graph_parts,
)
from branespace.data_layer.common.agent_custody.turns.records import (
    SELECTION_FIELDS,
    TURN_FIELDS,
    turn_challenge_parts,
    turn_projection_parts,
)
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.agents.sessions.personal_turns import require_turn_facts
from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnRows
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePersistenceError,
)

_ATTACHMENT_FIELDS = tuple(AgentSessionTurnAttachment.__dataclass_fields__)
_MAXIMUM_ROWS = MAXIMUM_GRAPH_ROWS + 1 + 9 + 6 + 1


def _attachment_parts(turn_id, *, dialect):
    native = _Native(dialect)
    bind, table = native.bind, native.table
    ordinal = "CAST(ordinal AS SIGNED)" if dialect == "mysql" else "ordinal"
    dual = " FROM dual" if dialect == "oracle" else ""
    return (
        [
            "ftr_attachments AS (SELECT a.*,ROW_NUMBER() OVER (ORDER BY position) AS ordinal "
            f"FROM {table('conversation_agent_turn_attachments')} a "
            f"WHERE turn_id={bind('ftr_turn_id')})",
            "ftr_witness AS (SELECT CASE WHEN EXISTS (SELECT 1 FROM "
            f"{table('relation_participants')} p JOIN {table('relations')} r ON r.id=p.relation_id "
            f"WHERE p.target_type='brane' AND p.target_id={bind('ftr_turn_id')} "
            f"AND r.relation_type={bind('ftr_attachment_kind')}) THEN 1 ELSE 0 END "
            "AS attachment_graph" + dual + ")",
        ],
        [
            "SELECT 'ftr_attachment' AS record_role,turn_id AS record_key,"
            f"{ordinal} AS record_position FROM ftr_attachments WHERE ordinal<=9",
            "SELECT 'ftr_witness' AS record_role,'1' AS record_key,0 AS record_position" + dual,
        ],
        [
            f"a.{name} AS ftr_attachment_{name}"
            for name in (*_ATTACHMENT_FIELDS, "relation_id", "egress_confirmed")
        ]
        + ["w.attachment_graph AS ftr_attachment_graph"],
        [
            "LEFT JOIN ftr_attachments a ON k.record_role='ftr_attachment' "
            "AND a.turn_id=k.record_key AND a.ordinal=k.record_position",
            "LEFT JOIN ftr_witness w ON k.record_role='ftr_witness'",
        ],
        {
            "ftr_turn_id": turn_id,
            "ftr_attachment_kind": CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
        },
    )


def read_function_turn(connection, *, dialect, turn_id, turns=None, current=None):
    turn_id = validate_uuid("turn_id", turn_id)
    parts, challenge_records = function_turn_parts(turn_id, dialect)
    sql, parameters = statement(parts, dialect=dialect, maximum_rows=_MAXIMUM_ROWS)
    records = _read(connection, sql, parameters, dialect=dialect, bound=_MAXIMUM_ROWS)
    return decode_function_turn(records, dialect, turns, current, challenge_records)


def function_turn_parts(turn_id, dialect):
    challenge_records = import_module(
        "branespace.data_layer.sqlite.agents.challenges.records"
        if dialect == "sqlite"
        else "branespace.data_layer.common.sequential.challenge_records"
    )
    return (
        turn_projection_parts(turn_id, dialect=dialect),
        turn_graph_parts(dialect=dialect, turn_id=turn_id),
        turn_challenge_parts(dialect=dialect, challenge_fields=challenge_records.CHALLENGE_COLUMNS),
        _attachment_parts(turn_id, dialect=dialect),
    ), challenge_records


def decode_function_turn(records, dialect, turns, current, challenge_records):
    def rows(role):
        return tuple(row for row in records if row["record_role"] == role)

    projected = rows("iv_projection")
    graph = decode_turn_graph(records, dialect=dialect)
    if not projected and not graph.lifecycle:
        return None
    if len(projected) != 1 or not 1 <= len(graph.lifecycle) <= 5:
        raise ValueError("function_tool_turn_history_invalid")
    if graph.brane is None:
        raise ValueError("function_tool_turn_brane_missing")
    attachment_rows = sorted(rows("ftr_attachment"), key=lambda row: row["record_position"])
    attachments = tuple(
        AgentSessionTurnAttachment(
            **{name: row["ftr_attachment_" + name] for name in _ATTACHMENT_FIELDS}
        )
        for row in attachment_rows
    )
    row = projected[0]
    turn = AgentSessionTurnRecord(
        **{name: row["iv_turn_" + name] for name in TURN_FIELDS},
        selection=AgentSessionTurnSelection(
            **{name: row["iv_turn_" + name] for name in SELECTION_FIELDS}
        ),
        attachments=attachments,
        attachment_egress_confirmed=bool(attachments),
    )
    if dialect != "sqlite":
        _require_native_turn(
            turns,
            current,
            turn,
            graph.lifecycle,
            row,
            attachment_rows,
            rows("ftr_witness"),
            dialect=dialect,
        )
    bound = tuple(
        event
        for event in graph.lifecycle
        if event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
    )
    if len(bound) > 1:
        raise ValueError("function_tool_turn_binding_not_unique")
    challenge = None
    values = rows("iv_challenge")
    if bound:
        selector = validate_uuid("initial_challenge_id", bound[0].payload["initial_challenge_id"])
        if len(values) > 1 or values and values[0]["record_key"] != selector:
            raise SequentialRunChallengePersistenceError("Initial Run challenge is ambiguous.")
        if values:
            challenge = challenge_records._challenge_from_row_or_none(
                {
                    name: values[0]["iv_challenge_" + name]
                    for name in challenge_records.CHALLENGE_COLUMNS
                }
            )
            if challenge is None:
                raise SequentialRunChallengePersistenceError(
                    "Durable initial Run challenge is invalid."
                )
    elif values:
        raise SequentialRunChallengePersistenceError("Initial Run challenge has no binding.")
    return FunctionToolTurnRows(
        turn,
        graph.brane,
        graph.brane_event,
        graph.lifecycle,
        graph.relations,
        graph.relation_events,
        challenge,
    )


def _require_native_turn(
    turns, current, turn, lifecycle, projected, attachments, witness, *, dialect
):
    # The native adapters have always validated their turn projection here.
    # Use the existing pure canonical validator on the rows already acquired;
    # SQLite's raw fact reader retains application-owned lifecycle validation.
    managed = require_turn_facts(turn, lifecycle)
    cohort = current.identity.history_id if managed is None else managed.history_id
    if (
        projected["iv_turn_history_id"] != cohort
        or managed is not None
        and managed.store_id != current.identity.store_id
    ):
        raise AgentSessionTurnValidationError("Turn belongs to another store or history.")
    # Retain both the projection cohort and the original function-turn reader's
    # identity-history check, including restored-history transition policy.
    for history_id in dict.fromkeys((cohort, current.identity.history_id)):
        turns._history.require_fact_history(
            history_id, lifecycle[0].sequence, last_sequence=lifecycle[-1].sequence
        )
    if (
        len(witness) != 1
        or type(witness[0]["ftr_attachment_graph"]) is not int
        or witness[0]["ftr_attachment_graph"] not in (0, 1)
        or any(
            type(row["ftr_attachment_egress_confirmed"]) is not int
            or row["ftr_attachment_egress_confirmed"] != 1
            for row in attachments
        )
    ):
        raise AgentSessionTurnValidationError("Accepted turn attachment projection is unavailable.")
    if attachments:
        native = import_module(f"branespace.data_layer.{dialect}.agents.conversations.attachments")
        native.require_attachment_facts(
            turns._connection,
            turns._transactions,
            turn,
            tuple(row["ftr_attachment_relation_id"] for row in attachments),
        )
    elif witness[0]["ftr_attachment_graph"]:
        raise AgentSessionTurnValidationError("Accepted turn attachment projection is unavailable.")
