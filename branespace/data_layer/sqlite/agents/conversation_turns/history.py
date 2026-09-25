"""Bounded projection reads for the current conversation context contract."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_uuid,
)


@dataclass(frozen=True, slots=True)
class ConversationHistoryTurnCandidate:
    turn_id: str
    accepted_event_sequence: int
    submitted_message_id: str
    submitted_content_object_id: str
    output_message_id: str | None
    output_content_object_id: str | None
    state: AgentSessionTurnState = AgentSessionTurnState.COMPLETED


def conversation_history_before(
    connection: sqlite3.Connection,
    *,
    conversation_id: str,
    accepted_event_sequence: int,
    limit: int,
) -> tuple[ConversationHistoryTurnCandidate, ...]:
    conversation_id = validate_uuid("conversation_id", conversation_id)
    if type(accepted_event_sequence) is not int or accepted_event_sequence < 1:
        raise AgentSessionTurnValidationError("turn watermark is invalid.")
    if type(limit) is not int or not 1 <= limit <= AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT:
        raise AgentSessionTurnValidationError("history candidate limit is invalid.")
    rows = connection.execute(
        """
        SELECT turn_id, accepted_event_sequence, state,
               submitted_message_id, submitted_content_object_id,
               output_message_id, output_content_object_id
        FROM conversation_agent_turns
        WHERE conversation_id = ?
          AND state IN ('completed', 'failed', 'cancelled')
          AND accepted_event_sequence < ?
        ORDER BY accepted_event_sequence DESC LIMIT ?
        """,
        (conversation_id, accepted_event_sequence, limit),
    ).fetchall()
    return tuple(
        ConversationHistoryTurnCandidate(
            turn_id=row["turn_id"],
            accepted_event_sequence=row["accepted_event_sequence"],
            submitted_message_id=row["submitted_message_id"],
            submitted_content_object_id=row["submitted_content_object_id"],
            output_message_id=row["output_message_id"],
            output_content_object_id=row["output_content_object_id"],
            state=AgentSessionTurnState(row["state"]),
        )
        for row in rows
    )
