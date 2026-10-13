"""Bounded canonical conversation-turn joins for function-tool inspection."""

from __future__ import annotations

from branespace.data_layer.sqlite.agents.challenges import SQLiteSequentialRunChallengeStore
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    validate_uuid,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    RELATION_CREATED_EVENT_TYPE,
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
TURN_INSPECTION_RELATIONS = (
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
)


def function_tool_turn_for_run(connection, *, job_id, run_id):
    projected = connection.execute(
        "SELECT turn_id FROM conversation_agent_turns WHERE job_id = ? OR run_id = ? LIMIT 2",
        (job_id, run_id),
    ).fetchall()
    canonical = connection.execute(
        f"""SELECT DISTINCT json_extract(payload_json, '$.turn_id') AS turn_id
            FROM events WHERE event_type IN ({",".join("?" for _ in TURN_LIFECYCLE_EVENTS)})
            AND (json_extract(payload_json, '$.job_id') = ? OR
                 json_extract(payload_json, '$.run_id') = ?) LIMIT 2""",
        (*TURN_LIFECYCLE_EVENTS, job_id, run_id),
    ).fetchall()
    related = connection.execute(
        """SELECT DISTINCT turn.target_id AS turn_id FROM relations AS relation
           JOIN relation_participants AS turn ON turn.relation_id = relation.id
           JOIN relation_participants AS target ON target.relation_id = relation.id
           WHERE relation.relation_type = ? AND turn.role = 'turn'
             AND turn.target_type = 'brane' AND
             ((target.role = 'job' AND target.target_type = 'job' AND target.target_id = ?)
               OR (target.role = 'run' AND target.target_type = 'run' AND target.target_id = ?))
           LIMIT 2""",
        (CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE, job_id, run_id),
    ).fetchall()
    ids = {row["turn_id"] for row in (*projected, *canonical, *related)}
    if len(ids) > 1:
        raise ValueError("function_tool_turn_join_not_unique")
    if not ids:
        return None
    return function_tool_turn_by_id(connection, turn_id=ids.pop())


def function_tool_turn_by_id(connection, *, turn_id):
    turn = SQLiteAgentSessionTurnStore(connection).get(turn_id)
    rows = connection.execute(
        f"""SELECT id FROM events WHERE
            event_type IN ({",".join("?" for _ in TURN_LIFECYCLE_EVENTS)})
            AND json_extract(payload_json, '$.turn_id') = ? ORDER BY sequence LIMIT 6""",
        (*TURN_LIFECYCLE_EVENTS, turn_id),
    ).fetchall()
    if turn is None and not rows:
        return None
    if turn is None or not 1 <= len(rows) <= 5:
        raise ValueError("function_tool_turn_history_invalid")
    events = SQLiteEventStore(connection)
    brane = SQLiteBraneStore(connection).get_brane(turn_id)
    if brane is None:
        raise ValueError("function_tool_turn_brane_missing")
    brane_event = _creation_event(connection, events, brane, BRANE_CREATED_EVENT_TYPE, "brane_id")
    lifecycle = tuple(events.get_event(row["id"]) for row in rows)
    relations = SQLiteRelationStore(connection).list_relations_for_target_by_types(
        target_type="brane",
        target_id=turn_id,
        relation_types=TURN_INSPECTION_RELATIONS,
        limit=5,
    )
    relation_events = tuple(
        _creation_event(connection, events, relation, RELATION_CREATED_EVENT_TYPE, "relation_id")
        for relation in relations
    )
    if any(event is None for event in (brane_event, *lifecycle, *relation_events)):
        raise ValueError("function_tool_turn_facts_missing")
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
        turn, brane, brane_event, lifecycle, relations, relation_events, challenge
    )


def function_tool_turn_context_events(connection, *, turn_id):
    rows = connection.execute(
        """SELECT id FROM events WHERE event_type = ?
           AND json_extract(payload_json, '$.turn_id') = ? ORDER BY sequence LIMIT 2""",
        (AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE, turn_id),
    ).fetchall()
    events = SQLiteEventStore(connection)
    return tuple(events.get_event(row["id"]) for row in rows)


def _creation_event(connection, events, record, event_type, identity_field):
    if identity_field not in {"brane_id", "relation_id"}:
        raise ValueError
    rows = connection.execute(
        f"""SELECT id FROM events WHERE event_type = ?
            AND json_extract(payload_json, '$.{identity_field}') = ? LIMIT 2""",
        (event_type, record.id),
    ).fetchall()
    if len(rows) != 1 or rows[0]["id"] != record.source_event_id:
        raise ValueError("function_tool_turn_creation_not_unique")
    return events.get_event(record.source_event_id)


class SQLiteFunctionToolTurnStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    def by_id(self, turn_id):
        return function_tool_turn_by_id(self._connection, turn_id=turn_id)

    def for_run(self, *, job_id, run_id):
        return function_tool_turn_for_run(
            self._connection,
            job_id=validate_uuid("job_id", job_id),
            run_id=validate_uuid("run_id", run_id),
        )

    def context_events(self, turn_id):
        return function_tool_turn_context_events(self._connection, turn_id=turn_id)

    def mark_run_bound(self, *, scope, **transition):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        return SQLiteAgentSessionTurnStore(self._connection).mark_function_tool_run_bound(
            **transition
        )
