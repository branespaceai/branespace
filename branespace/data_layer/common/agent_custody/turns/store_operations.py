"""Direct turn operations shared by the four server stores.

Each store retains its transaction, history reader and native mutation.
As in personal_operations, bind methods directly for native reader checks.
"""

from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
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
