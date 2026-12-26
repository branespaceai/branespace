"""Direct turn operations shared by the four server stores.

Each store retains its transaction, history reader and native mutation.
As in personal_operations, bind methods directly for native reader checks.
"""

import json

from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_uuid,
)


def mark_running(
    self, *, turn_id, expected_revision, generation_id, event_id, event_sequence, timestamp
):
    return self._change(
        turn_id,
        expected_revision,
        AgentSessionTurnState.QUEUED,
        state=AgentSessionTurnState.RUNNING,
        claimed_generation_id=generation_id,
        latest_event_id=event_id,
        latest_event_sequence=event_sequence,
        reason_code="dispatch_started",
        reason="Core started durable turn execution.",
        updated_at=timestamp,
        started_at=timestamp,
    )


def mark_cancellation_requested(
    self, *, turn_id, expected_revision, event_id, event_sequence, timestamp
):
    return self._change(
        turn_id,
        expected_revision,
        AgentSessionTurnState.RUNNING,
        state=AgentSessionTurnState.CANCELLATION_REQUESTED,
        latest_event_id=event_id,
        latest_event_sequence=event_sequence,
        reason_code="cancellation_requested",
        reason="Core accepted cancellation and fenced output publication.",
        updated_at=timestamp,
    )


def mark_cancelled(
    self,
    *,
    scope=None,
    turn_id,
    expected_revision,
    expected_state,
    event_id,
    event_sequence,
    timestamp,
    agent_run_invocation_id=None,
    job_id=None,
    run_id=None,
    move_id=None,
):
    if expected_state not in {
        AgentSessionTurnState.QUEUED,
        AgentSessionTurnState.CANCELLATION_REQUESTED,
    }:
        raise AgentSessionTurnValidationError("cancellation source state is invalid.")
    return self._change(
        turn_id,
        expected_revision,
        expected_state,
        scope=scope,
        state=AgentSessionTurnState.CANCELLED,
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        latest_event_id=event_id,
        latest_event_sequence=event_sequence,
        reason_code="operator_cancelled",
        reason="Core cancelled the durable turn.",
        updated_at=timestamp,
        terminal_at=timestamp,
    )


def mark_terminal(
    self,
    *,
    scope=None,
    turn_id,
    expected_revision,
    state,
    expected_state=AgentSessionTurnState.RUNNING,
    event_id,
    event_sequence,
    reason_code,
    reason,
    timestamp,
    agent_run_invocation_id,
    job_id,
    run_id,
    move_id,
    output_message_id=None,
    output_content_object_id=None,
):
    if state not in {
        AgentSessionTurnState.COMPLETED,
        AgentSessionTurnState.FAILED,
        AgentSessionTurnState.OUTCOME_UNKNOWN,
    }:
        raise AgentSessionTurnValidationError("terminal turn state is invalid.")
    if expected_state not in {
        AgentSessionTurnState.RUNNING,
        AgentSessionTurnState.CANCELLATION_REQUESTED,
    }:
        raise AgentSessionTurnValidationError("terminal source state is invalid.")
    return self._change(
        turn_id,
        expected_revision,
        expected_state,
        scope=scope,
        state=state,
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        output_message_id=output_message_id,
        output_content_object_id=output_content_object_id,
        latest_event_id=event_id,
        latest_event_sequence=event_sequence,
        reason_code=reason_code,
        reason=reason,
        updated_at=timestamp,
        terminal_at=timestamp,
    )


def accepted_history(self, record, accepted, history, *, last_sequence=None):
    try:
        payload = json.loads(accepted["payload_json"])
        if (
            accepted["source"] != AGENT_SESSION_TURN_EVENT_SOURCE
            or accepted["event_type"] != "kernel.conversation.turn.accepted"
            or accepted["id"] != record.accepted_event_id
            or accepted["sequence"] != record.accepted_event_sequence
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
        if "managed" in payload:
            managed = payload["managed"]
            if (
                record.command_origin != "managed.http"
                or managed["store_id"] != history.identity.store_id
                or accepted["actor_id"] != managed["principal_id"]
            ):
                raise ValueError
            history_id = validate_uuid("history_id", managed["history_id"])
        else:
            if record.command_origin == "managed.http":
                raise ValueError
            history_id = history.identity.history_id
        self._history.require_fact_history(
            history_id, accepted["sequence"], last_sequence=last_sequence
        )
        return history_id
    except KeyError, TypeError, ValueError:
        raise AgentSessionTurnValidationError("Turn acceptance history is unavailable.") from None
