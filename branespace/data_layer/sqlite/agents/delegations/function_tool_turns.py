"""Bounded canonical conversation-turn joins for function-tool inspection."""

from __future__ import annotations

from branespace.data_layer.common.agent_custody.turns.consent_reads import read_turn_consent
from branespace.data_layer.common.agent_custody.turns.function_reads import read_function_turn
from branespace.data_layer.common.agent_custody.turns.run_binding import read_run_turn_id
from branespace.data_layer.common.transactions.phase import read_observed_record, repository_write
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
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
    return read_function_turn(connection, dialect="sqlite", turn_id=turn_id)


def function_tool_turn_context_events(connection, *, turn_id):
    rows = connection.execute(
        """SELECT * FROM events WHERE event_type = ?
           AND json_extract(payload_json, '$.turn_id') = ? ORDER BY sequence LIMIT 2""",
        (AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE, turn_id),
    ).fetchall()
    return tuple(event_from_row(row) for row in rows)


class SQLiteFunctionToolTurnStore:
    def __init__(self, connection, transactions, *, consent_reader=None):
        self._connection, self._transactions = connection, transactions

        self._consent_reader = consent_reader

    def consent_facts(self, turn_id, *, caller_session):
        return read_turn_consent(self, turn_id, caller_session=caller_session)

    def consent_facts_for_claim(self, turn_id, *, caller_session, claimed, grants=()):
        return read_turn_consent(
            self, turn_id, caller_session=caller_session, hint=claimed, grants=grants
        )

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

    def observed_context_selection(self, turn_id, *, caller_session):
        from branespace.data_layer.common.agent_custody.turns.consent_reads import (
            observed_context_selection,
        )

        return observed_context_selection(self, caller_session, turn_id)

    def context_events(self, turn_id):
        return function_tool_turn_context_events(self._connection, turn_id=turn_id)

    def mark_run_bound(self, *, scope, **transition):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        # The native UPDATE requires state=running; no eligible earlier turn changes.
        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            return SQLiteAgentSessionTurnStore(self._connection).mark_function_tool_run_bound(
                **transition
            )
