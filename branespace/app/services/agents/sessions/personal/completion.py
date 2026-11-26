"""Publish a proven model result within the caller-owned transaction."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

from branespace.app.services.agents.conversations.messages.message_graph import (
    MessageGraphWriteError,
    PreparedModelInputLineage,
    prepare_text_blocks_content,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _require_claimed_record,
    _require_current_claim,
    _require_current_generation,
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    completion_event_fields,
    publish_completed_turn_message,
    record_completed_message_graph,
)
from branespace.app.services.agents.sessions.personal.lineage import (
    _record_model_input_lineage,
    _validated_model_input_lineage,
)
from branespace.app.services.agents.sessions.personal.turn_state import _cancel_current_turn
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactResponse,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContractValidationError,
    AgentRunResponse,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    agent_run_execution_profile_authors_artifacts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    validate_uuid,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectStoreIntegrityError,
)


def complete_turn_in_current_transaction(
    *,
    events,
    turns,
    registry,
    content_store,
    scope,
    lineage_participants,
    app_home: Path,
    clock: Callable[[], datetime],
    claimed: AgentSessionTurnRecord,
    generation_id: str,
    response_payload: Mapping[str, Any],
    agent_run_invocation_id: str,
    model_invocation_terminal_event_id: str,
    model_input_message_ids: Sequence[str],
    agent_run_authority_scope: str,
    actor_id: str | None,
    artifact_ownership=None,
    artifact_principal_scope=None,
    _require_current_turn=False,
) -> AgentSessionTurnRecord:
    _require_claimed_record(claimed, generation_id=generation_id)
    try:
        response = (
            AgentRunArtifactResponse.from_payload(response_payload)
            if agent_run_execution_profile_authors_artifacts(claimed.execution_profile)
            else AgentRunResponse.from_payload(response_payload)
        )
    except AgentRunContractValidationError as exc:
        raise AgentSessionConflict("Agent Run returned an invalid public response.") from exc
    if response.payload["job_id"] != claimed.job_id and claimed.job_id is not None:
        raise AgentSessionConflict("Agent Run completion identity drifted.")
    job_id = response.payload["job_id"]
    run_id = response.payload["run_id"]
    move_id = response.payload["move_id"]
    agent_run_invocation_id = validate_uuid(
        "agent_run_invocation_id",
        agent_run_invocation_id,
    )
    terminal_event_id, lineage_message_ids = _validated_model_input_lineage(
        submitted_message_id=claimed.submitted_message_id,
        terminal_event_id=model_invocation_terminal_event_id,
        history_message_ids=model_input_message_ids,
        terminal_required=True,
    )
    artifact_drafts = response.artifacts if type(response) is AgentRunArtifactResponse else ()
    timestamp = _timestamp_milliseconds(clock())
    current = (turns.require if _require_current_turn else turns.get)(claimed.turn_id)
    if current is not None and current.state is AgentSessionTurnState.CANCELLATION_REQUESTED:
        _require_current_generation(
            current,
            claimed=claimed,
            generation_id=generation_id,
        )
        _record_model_input_lineage(
            participants=lineage_participants,
            events=events,
            turns=turns,
            registry=registry,
            scope=scope,
            current=current,
            claimed=claimed,
            terminal_event_id=terminal_event_id,
            message_ids=lineage_message_ids,
            agent_run_invocation_id=agent_run_invocation_id,
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            agent_run_authority_scope=agent_run_authority_scope,
            expected_agent_run_state="completed",
            actor_id=current.selection.agent_provider_plugin_id,
        )
        return _cancel_current_turn(
            registry=registry,
            scope=scope,
            events=events,
            turns=turns,
            current=current,
            timestamp=timestamp,
            agent_run_invocation_id=agent_run_invocation_id,
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            actor_id=actor_id,
        )
    _require_current_claim(current, claimed=claimed, generation_id=generation_id)
    preceding_input = _record_model_input_lineage(
        participants=lineage_participants,
        events=events,
        turns=turns,
        registry=registry,
        scope=scope,
        current=current,
        claimed=claimed,
        terminal_event_id=terminal_event_id,
        message_ids=lineage_message_ids,
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        agent_run_authority_scope=agent_run_authority_scope,
        expected_agent_run_state="completed",
        actor_id=current.selection.agent_provider_plugin_id,
        with_answer=not artifact_drafts,
    )
    try:
        stored_output = prepare_text_blocks_content(
            response.text_outputs,
        )
    except MessageGraphWriteError as exc:
        raise AgentSessionUnavailable("Agent Run output could not be stored.") from exc
    try:
        objects = LocalObjectStore(root=app_home / "objects")
        stored_artifacts = tuple(objects.put(draft.content) for draft in artifact_drafts)
    except (OSError, ObjectStoreIntegrityError) as exc:
        raise AgentSessionUnavailable("Agent Run artifact output could not be stored.") from exc
    completion = partial(
        completion_event_fields,
        current=current,
        actor_id=actor_id,
        invocation_id=agent_run_invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        terminal_id=terminal_event_id,
        input_ids=lineage_message_ids,
    )
    lineage = preceding_input if isinstance(preceding_input, PreparedModelInputLineage) else None
    if not artifact_drafts:
        selected = publish_completed_turn_message(
            turns=turns,
            registry=registry,
            content_store=content_store,
            events=events,
            scope=scope,
            current=current,
            content=stored_output,
            fields_for_message=completion,
            timestamp=timestamp,
            reason="Core completed the durable turn.",
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            preceding_input=lineage,
        )
        if selected is not NotImplemented:
            return selected
    output, output_artifacts = record_completed_message_graph(
        registry=registry,
        scope=scope,
        conversation_id=claimed.conversation_id,
        turn_id=claimed.turn_id,
        content=stored_output,
        content_store=content_store,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        actor_id=actor_id,
        drafts=artifact_drafts,
        stored_objects=stored_artifacts,
        ownership=artifact_ownership,
        principal_scope=artifact_principal_scope,
        preceding_input=lineage,
    )
    fields = completion(output.message_id, output.content_object_id, output_artifacts)
    write = getattr(type(turns), "append_transition", None)
    if write is not None and scope is not None:
        selected = write(
            turns,
            scope=scope,
            events=events,
            previous=current,
            fields=fields,
            timestamp=timestamp,
            reason="Core completed the durable turn.",
        )
        if selected is not NotImplemented:
            return selected
    event = events.append_in_current_transaction(scope=scope, **fields)
    return turns.mark_terminal(
        turn_id=claimed.turn_id,
        expected_revision=current.revision,
        state=AgentSessionTurnState.COMPLETED,
        event_id=event.id,
        event_sequence=event.sequence,
        reason_code="completed",
        reason="Core completed the durable turn.",
        timestamp=timestamp,
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        output_message_id=output.message_id,
        output_content_object_id=output.content_object_id,
    )
