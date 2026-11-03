"""Bounded canonical conversation-turn joins for function-tool inspection."""

from __future__ import annotations

from branespace.data_layer.agent_custody.turns.graph import decode_turn_graph, read_turn_graph
from branespace.data_layer.agent_custody.turns.run_binding import read_run_turn_id
from branespace.data_layer.sqlite.agents.challenges import SQLiteSequentialRunChallengeStore
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.transactions.phase import read_observed_record
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
    validate_uuid,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnRows

TURN_LIFECYCLE_EVENTS = (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
)


def function_tool_turn_for_run(connection, *, job_id, run_id):
    identity = read_run_turn_id(connection, dialect="sqlite", job_id=job_id, run_id=run_id)
    return None if identity is None else function_tool_turn_by_id(connection, turn_id=identity)


def function_tool_turn_by_id(connection, *, turn_id):
    turn_id = validate_uuid("turn_id", turn_id)
    turn = SQLiteAgentSessionTurnStore(connection).get(turn_id)
    graph = decode_turn_graph(read_turn_graph(connection, dialect="sqlite", turn_id=turn_id),
        dialect="sqlite")
    lifecycle = graph.lifecycle
    if turn is None and not lifecycle:
        return None
    if turn is None or not 1 <= len(lifecycle) <= 5:
        raise ValueError("function_tool_turn_history_invalid")
    if graph.brane is None:
        raise ValueError("function_tool_turn_brane_missing")
    bound = tuple(
        event for event in lifecycle if event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
    )
    if len(bound) > 1:
        raise ValueError("function_tool_turn_binding_not_unique")
    challenge = (
        None
        if not bound
        else SQLiteSequentialRunChallengeStore(
            connection, transactions=SQLiteUnitOfWork(connection)
        ).get(bound[0].payload["initial_challenge_id"])
    )
    return FunctionToolTurnRows(
        turn, graph.brane, graph.brane_event, lifecycle,
        graph.relations, graph.relation_events, challenge
    )


def function_tool_turn_context_events(connection, *, turn_id):
    rows = connection.execute(
        """SELECT * FROM events WHERE event_type = ?
           AND json_extract(payload_json, '$.turn_id') = ? ORDER BY sequence LIMIT 2""",
        (AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE, turn_id),
    ).fetchall()
    return tuple(event_from_row(row) for row in rows)


class SQLiteFunctionToolTurnStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    def by_id(self, turn_id):
        return function_tool_turn_by_id(self._connection, turn_id=turn_id)

    def for_run(self, *, job_id, run_id):
        job_id, run_id = validate_uuid("job_id", job_id), validate_uuid("run_id", run_id)
        return read_observed_record(
            self,
            participant="function_tool_turns",
            key=("for_run", job_id, run_id),
            read=lambda: function_tool_turn_for_run(self._connection, job_id=job_id, run_id=run_id),
        )

    def context_events(self, turn_id):
        return function_tool_turn_context_events(self._connection, turn_id=turn_id)

    def mark_run_bound(self, *, scope, **transition):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        return SQLiteAgentSessionTurnStore(self._connection).mark_function_tool_run_bound(
            **transition
        )
