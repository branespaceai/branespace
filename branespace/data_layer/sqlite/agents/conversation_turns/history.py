"""Bounded projection reads for the current conversation context contract."""

from __future__ import annotations

import json
import sqlite3

from branespace.kernel.domain.agents.sessions.history import (
    ConversationHistoryTurnCandidate as ConversationHistoryTurnCandidate,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_uuid,
)


def latest_turn_record(connection, *, conversation_id, record_from_row):
    conversation_id = validate_uuid("conversation_id", conversation_id)
    accepted = connection.execute(
        "SELECT * FROM events WHERE event_type = 'kernel.conversation.turn.accepted' "
        "AND json_extract(payload_json, '$.conversation_id') = ? ORDER BY sequence DESC LIMIT 1",
        (conversation_id,),
    ).fetchone()
    if accepted is None:
        if (
            connection.execute(
                "SELECT 1 FROM conversation_agent_turns WHERE conversation_id = ? LIMIT 1",
                (conversation_id,),
            ).fetchone()
            is not None
        ):
            raise AgentSessionTurnValidationError("Canonical latest turn is unavailable.")
        return None
    try:
        payload = json.loads(accepted["payload_json"])
        turn_id = validate_uuid("turn_id", payload["turn_id"])
        row = connection.execute(
            "SELECT * FROM conversation_agent_turns WHERE turn_id = ? AND conversation_id = ?",
            (turn_id, conversation_id),
        ).fetchone()
        latest = connection.execute(
            "SELECT * FROM events WHERE json_extract(payload_json, '$.turn_id') = ? "
            "AND event_type IN ('kernel.conversation.turn.accepted',"
            "'kernel.conversation.turn.dispatch_started','kernel.conversation.turn.cancellation_requested',"
            "'kernel.conversation.turn.cancelled','kernel.conversation.turn.completed',"
            "'kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown') "
            "ORDER BY sequence DESC LIMIT 1",
            (turn_id,),
        ).fetchone()
        if row is None or latest is None:
            raise ValueError
        record = record_from_row(row)
        current = json.loads(latest["payload_json"])
        suffix = {"queued": "accepted", "running": "dispatch_started"}.get(
            record.state, record.state.value
        )
        if (
            accepted["source"] != AGENT_SESSION_TURN_EVENT_SOURCE
            or record.accepted_event_id != accepted["id"]
            or record.accepted_event_sequence != accepted["sequence"]
            or record.latest_event_id != latest["id"]
            or record.latest_event_sequence != latest["sequence"]
            or latest["source"] != AGENT_SESSION_TURN_EVENT_SOURCE
            or latest["event_type"] != "kernel.conversation.turn." + suffix
            or current["turn_id"] != turn_id
            or current["conversation_id"] != conversation_id
        ):
            raise ValueError
        for field in (
            "turn_id",
            "conversation_id",
            "submitted_message_id",
            "submitted_content_object_id",
            "execution_profile",
            "command_origin",
        ):
            if payload[field] != getattr(record, field):
                raise ValueError
        if record.command_origin == "managed.http":
            provider = payload["agent_provider_plugin_id"]
            latest_actor = (
                provider
                if record.state in {"completed", "failed", "outcome_unknown"}
                else payload["managed"]["principal_id"]
            )
            if (
                provider != record.selection.agent_provider_plugin_id
                or accepted["actor_id"] != payload["managed"]["principal_id"]
                or latest["actor_id"] != latest_actor
            ):
                raise ValueError
        if record.state is AgentSessionTurnState.QUEUED:
            if latest["id"] != accepted["id"] or record.revision != 1:
                raise ValueError
        elif (
            latest["sequence"] <= accepted["sequence"]
            or type(current["previous_revision"]) is not int
            or current["previous_revision"] != record.revision - 1
        ):
            raise ValueError
        return record
    except KeyError, TypeError, ValueError:
        raise AgentSessionTurnValidationError(
            "Canonical latest turn projection is unavailable."
        ) from None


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


def terminal_history_records(
    connection, *, conversation_id, before_sequence, limit, record_from_row
):
    conversation_id = validate_uuid("conversation_id", conversation_id)
    if type(limit) is not int or not 1 <= limit <= AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT:
        raise AgentSessionTurnValidationError("history candidate limit is invalid.")
    if before_sequence is not None and (type(before_sequence) is not int or before_sequence < 1):
        raise AgentSessionTurnValidationError("history cursor is invalid.")
    rows = connection.execute(
        "WITH facts AS (SELECT id, sequence, event_type, json_extract(payload_json, '$.turn_id') AS turn_id "
        "FROM events WHERE json_extract(payload_json, '$.conversation_id') = ? AND event_type IN "
        "('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started',"
        "'kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled',"
        "'kernel.conversation.turn.completed','kernel.conversation.turn.failed',"
        "'kernel.conversation.turn.outcome_unknown')), "
        "ranked AS (SELECT *, ROW_NUMBER() OVER (PARTITION BY turn_id ORDER BY sequence DESC) AS rank FROM facts) "
        "SELECT t.*, a.id AS canonical_accepted_id, a.sequence AS canonical_accepted_sequence, "
        "latest.id AS canonical_latest_id, latest.sequence AS canonical_latest_sequence "
        "FROM facts a JOIN ranked latest ON latest.turn_id = a.turn_id AND latest.rank = 1 "
        "LEFT JOIN conversation_agent_turns t ON t.turn_id = a.turn_id AND t.conversation_id = ? "
        "WHERE a.event_type = 'kernel.conversation.turn.accepted' AND latest.event_type IN "
        "('kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.cancelled') "
        + ("" if before_sequence is None else "AND a.sequence < ? ")
        + "ORDER BY a.sequence DESC LIMIT ?",
        (conversation_id, conversation_id, limit)
        if before_sequence is None
        else (conversation_id, conversation_id, before_sequence, limit),
    ).fetchall()
    for row in rows:
        if (
            row["turn_id"] is None
            or row["accepted_event_id"] != row["canonical_accepted_id"]
            or row["accepted_event_sequence"] != row["canonical_accepted_sequence"]
            or row["latest_event_id"] != row["canonical_latest_id"]
            or row["latest_event_sequence"] != row["canonical_latest_sequence"]
        ):
            raise AgentSessionTurnValidationError("Canonical history projection is unavailable.")
    return tuple(record_from_row(row) for row in rows)
