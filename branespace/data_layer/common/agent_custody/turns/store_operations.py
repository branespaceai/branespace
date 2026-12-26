"""Direct turn operations shared by the four server stores.

Each store retains its transaction, history reader and native mutation.
As in personal_operations, bind methods directly for native reader checks.
"""

import json
from dataclasses import replace

from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_FUNCTION_TOOL_PROFILES = (
    FUNCTION_TOOLS_PROFILE,
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)

_STANDARD_AGENT_PROFILES = (
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
)


def require_initial_turn(record, attachment_relation_ids):
    if (
        record.state is not AgentSessionTurnState.QUEUED
        or record.revision != 1
        or record.execution_profile
        not in {
            AGENT_SESSION_EXECUTION_PROFILE,
            AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE,
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
            AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
            *_FUNCTION_TOOL_PROFILES,
            *_STANDARD_AGENT_PROFILES,
        }
        or (
            record.web_presenter_session_id is not None
            and record.execution_profile
            not in (*_FUNCTION_TOOL_PROFILES, *_STANDARD_AGENT_PROFILES)
        )
        or (
            record.execution_profile
            == AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
            and record.command_origin not in {"local.cli", "local.http"}
        )
        or (
            record.execution_profile in _STANDARD_AGENT_PROFILES
            and record.command_origin not in {"local.cli", "local.http"}
        )
        or (
            record.execution_profile in _FUNCTION_TOOL_PROFILES
            and record.command_origin not in {"local.cli", "local.http", "remote.channel"}
        )
        or (
            record.command_origin == "remote.channel"
            and (
                record.execution_profile not in _FUNCTION_TOOL_PROFILES
                or record.web_presenter_session_id is not None
                or record.attachments
                or attachment_relation_ids
            )
        )
        or (
            record.command_origin == "managed.http"
            and (
                record.execution_profile
                not in (
                    AGENT_SESSION_EXECUTION_PROFILE,
                    AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE,
                )
            )
        )
    ):
        raise AgentSessionTurnValidationError(
            "Only an initial admitted direct, personal or remote Agent turn is supported."
        )


def require_queued_acceptance(store, record):
    history = store._current_history()
    accepted = store._accepted(record.turn_id)
    history_id = store._accepted_history(record, accepted, history)
    if history_id != history.history_id:
        raise AgentSessionTurnValidationError("Prior-history turns cannot acquire new execution.")
    if (
        record.latest_event_id != accepted["id"]
        or record.latest_event_sequence != accepted["sequence"]
    ):
        raise AgentSessionTurnValidationError("Initial turn differs from its accepted event.")
    store._active_records(record.conversation_id, history, exclude_turn_id=record.turn_id)
    return history_id


def changed_turn(previous, revision, expected_state, changes):
    if (
        type(revision) is not int
        or revision < 1
        or previous.revision != revision
        or previous.state != expected_state
    ):
        raise AgentSessionTurnValidationError("turn revision or state is no longer current.")
    current = replace(previous, revision=revision + 1, **changes)
    if current.latest_event_sequence <= previous.latest_event_sequence:
        raise AgentSessionTurnValidationError(
            "turn transition event is not newer than current state."
        )
    return current


def turn_update_parameters(current, previous, revision, fields):
    values = {name: getattr(current, name) for name in fields}
    values |= {
        "turn_id": previous.turn_id,
        "expected_revision": revision,
        "expected_state": previous.state.value,
        "expected_event": previous.latest_event_id,
    }
    return to_json_compatible(values)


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


# PostgreSQL has its own history snapshot and candidate handling.
def current_history(self):
    for participant in (self._history, self._conversations):
        if (
            participant._connection is not self._connection
            or participant._transactions is not self._transactions
        ):
            raise TransactionScopeError("Turn participants belong to another storage session.")
    return self._history.require_current(self._expected_history)


def active_for_conversation(self, conversation_id):
    conversation_id = validate_uuid("conversation_id", conversation_id)
    with self._snapshot():
        history = self._current_history()
        current = [
            record
            for record, cohort in self._active_records(conversation_id, history)
            if cohort == history.history_id
        ]
        if len(current) > 1:
            raise AgentSessionTurnValidationError("Current history has conflicting active turns.")
        return current[0] if current else None


def active_records(self, conversation_id, history, *, exclude_turn_id=None):
    from branespace.data_layer.common.agent_custody.turns.candidates import active_candidate_ids

    identities = active_candidate_ids(self, conversation_id, history, self._active_candidate_ids)
    records = []
    for identity in identities:
        # insert_queued owns this exact newly appended acceptance, which
        # legitimately has no projection until the same writer inserts it.
        if exclude_turn_id is not None and identity == exclude_turn_id:
            continue
        record, cohort = self._canonical_latest(self._accepted(identity), conversation_id, history)
        if record.state not in {
            AgentSessionTurnState.QUEUED,
            AgentSessionTurnState.RUNNING,
            AgentSessionTurnState.CANCELLATION_REQUESTED,
        }:
            raise AgentSessionTurnValidationError("Canonical active turn differs from projection.")
        records.append((record, cohort))
    return records


def get_session(self, conversation_id):
    with self._snapshot():
        self._current_history()
        return self._conversations.get_session(conversation_id)


def required(self, turn_id):
    record = self._projection(turn_id)
    if record is None:
        raise AgentSessionTurnValidationError("session turn was not persisted.")
    return record


def latest_for_history(store, conversation_id, history, accepted, projected):
    if accepted is None:
        if projected is not None:
            raise AgentSessionTurnValidationError("Canonical latest turn is unavailable.")
        return None
    record, cohort = store._canonical_latest(accepted, conversation_id, history)
    if cohort != history.history_id or projected is None or projected["turn_id"] != record.turn_id:
        raise AgentSessionTurnValidationError("Canonical latest turn is unavailable.")
    return record


def validate_turn_page(conversation_id, after_sequence, limit):
    conversation_id = validate_uuid("conversation_id", conversation_id)
    if type(limit) is not int or not 1 <= limit <= 101:
        raise AgentSessionTurnValidationError("turn limit must be between 1 and 101.")
    if after_sequence is not None and (type(after_sequence) is not int or after_sequence < 0):
        raise AgentSessionTurnValidationError("turn cursor is invalid.")
    return conversation_id


def validate_history_page(conversation_id, before_sequence, limit):
    from branespace.kernel.domain.agents.sessions.history_contracts import (
        CONVERSATION_HISTORY_PAGE_SIZE,
    )

    conversation_id = validate_uuid("conversation_id", conversation_id)
    if type(limit) is not int or not 1 <= limit <= CONVERSATION_HISTORY_PAGE_SIZE:
        raise AgentSessionTurnValidationError("history candidate limit is invalid.")
    if before_sequence is not None and (type(before_sequence) is not int or before_sequence < 1):
        raise AgentSessionTurnValidationError("history cursor is invalid.")
    return conversation_id


def require_history_projections(rows):
    for row in rows:
        if (
            row["turn_id"] is None
            or row["accepted_event_id"] != row["canonical_accepted_id"]
            or row["accepted_event_sequence"] != row["canonical_accepted_sequence"]
            or row["latest_event_id"] != row["canonical_latest_id"]
            or row["latest_event_sequence"] != row["canonical_latest_sequence"]
        ):
            raise AgentSessionTurnValidationError("Canonical history projection is unavailable.")
