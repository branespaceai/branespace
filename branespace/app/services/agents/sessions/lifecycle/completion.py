"""Atomic publication of proven model and sequential turn results."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from branespace.app.services.agents.conversations.messages.message_graph import (
    MessageGraphWriteError,
    record_message_graph_in_current_transaction,
    store_text_blocks_content,
)
from branespace.app.services.agents.sessions.context.model_lineage import (
    _record_model_input_lineage,
    _validated_model_input_lineage,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_OPERATION_ERRORS,
    _brane_registry,
    _require_claimed_record,
    _require_current_claim,
    _require_current_generation,
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    _output_artifact_event_payload,
    _record_execution_relations,
    _record_output_artifact_graphs,
)
from branespace.app.services.agents.sessions.lifecycle.sequential_completion import (
    SequentialCompletionProofUnavailable,
    require_proven_sequential_completion,
    require_sequential_completion_execution_profile,
)
from branespace.app.services.agents.sessions.lifecycle.turn_state import _cancel_current_turn
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    SQLiteAgentSessionTurnStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactDraft,
    AgentRunArtifactPublication,
    AgentRunArtifactResponse,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContractValidationError,
    AgentRunResponse,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    agent_run_execution_profile_authors_artifacts,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialContractValidationError,
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    turn_event_payload,
    validate_uuid,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectStoreIntegrityError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
)


def _require_proven_sequential_completion(
    *,
    app_home: Path,
    response: AgentRunSequentialResponse,
    invocation_id: str,
    execution_profile: str,
    bound_turn_id: str | None = None,
) -> None:
    try:
        require_proven_sequential_completion(
            app_home=app_home,
            response=response,
            invocation_id=invocation_id,
            execution_profile=execution_profile,
            bound_turn_id=bound_turn_id,
        )
    except SequentialCompletionProofUnavailable as exc:
        raise AgentSessionConflict(str(exc)) from None


def _require_sequential_completion_execution_profile(execution_profile: str) -> None:
    try:
        require_sequential_completion_execution_profile(execution_profile)
    except SequentialCompletionProofUnavailable as exc:
        raise AgentSessionConflict(str(exc)) from None


def complete_turn(
    *,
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
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            events = SQLiteEventStore(connection)
            registry = _brane_registry(connection, transactions=transactions, events=events)
            turns = SQLiteAgentSessionTurnStore(connection)
            with transactions.transaction() as scope:
                current = turns.get(claimed.turn_id)
                if (
                    current is not None
                    and current.state is AgentSessionTurnState.CANCELLATION_REQUESTED
                ):
                    _require_current_generation(
                        current,
                        claimed=claimed,
                        generation_id=generation_id,
                    )
                    _record_model_input_lineage(
                        connection=connection,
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
                _record_model_input_lineage(
                    connection=connection,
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
                try:
                    stored_output = store_text_blocks_content(
                        app_home,
                        response.text_outputs,
                    )
                except MessageGraphWriteError as exc:
                    raise AgentSessionUnavailable("Agent Run output could not be stored.") from exc
                try:
                    objects = LocalObjectStore(root=app_home / "objects")
                    stored_artifacts = tuple(
                        objects.put(draft.content) for draft in artifact_drafts
                    )
                except (OSError, ObjectStoreIntegrityError) as exc:
                    raise AgentSessionUnavailable(
                        "Agent Run artifact output could not be stored."
                    ) from exc
                output = record_message_graph_in_current_transaction(
                    registry=registry,
                    scope=scope,
                    conversation_id=claimed.conversation_id,
                    content_object_id=stored_output.object_id.value,
                    content_size_bytes=stored_output.size_bytes,
                    actor_id=actor_id,
                )
                output_artifacts = _record_output_artifact_graphs(
                    registry=registry,
                    scope=scope,
                    turn_id=claimed.turn_id,
                    drafts=artifact_drafts,
                    stored_objects=stored_artifacts,
                    actor_id=actor_id,
                )
                _record_execution_relations(
                    registry=registry,
                    scope=scope,
                    turn_id=claimed.turn_id,
                    output_message_id=output.message_id,
                    job_id=job_id,
                    run_id=run_id,
                    move_id=move_id,
                    actor_id=actor_id,
                )
                event = events.append(
                    event_type=AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
                    actor_id=actor_id,
                    source=AGENT_SESSION_TURN_EVENT_SOURCE,
                    payload=turn_event_payload(
                        {
                            "turn_id": claimed.turn_id,
                            "conversation_id": claimed.conversation_id,
                            "output_message_id": output.message_id,
                            "output_content_object_id": output.content_object_id,
                            "agent_run_invocation_id": agent_run_invocation_id,
                            "job_id": job_id,
                            "run_id": run_id,
                            "move_id": move_id,
                            "model_invocation_terminal_event_id": terminal_event_id,
                            "model_input_message_ids": list(lineage_message_ids),
                            "output_artifacts": [
                                _output_artifact_event_payload(item) for item in output_artifacts
                            ],
                            "previous_revision": current.revision,
                        }
                    ),
                )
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
    except AgentSessionError:
        raise
    except TransactionOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown("turn completion outcome is unknown.") from exc
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("durable turn could not be completed.") from exc


def complete_sequential_turn(
    *,
    app_home: Path,
    clock: Callable[[], datetime],
    claimed: AgentSessionTurnRecord,
    generation_id: str,
    response_payload: Mapping[str, Any],
    agent_run_invocation_id: str,
    artifacts: AgentRunArtifactPublication | None,
    actor_id: str | None,
    _constructed_output,
) -> AgentSessionTurnRecord:
    """Publish one freshly proven ADR-123 terminal result into its conversation."""

    _require_claimed_record(claimed, generation_id=generation_id)
    _require_sequential_completion_execution_profile(claimed.execution_profile)
    try:
        response = AgentRunSequentialResponse(response_payload)
    except AgentRunSequentialContractValidationError as exc:
        raise AgentSessionConflict("sequential Agent Run returned an invalid response.") from exc
    invocation_id = validate_uuid("agent_run_invocation_id", agent_run_invocation_id)
    job_id = response.payload["job_id"]
    run_id = response.payload["run_id"]
    move_id = response.payload["final_move_id"]
    if move_id is None:
        raise AgentSessionConflict("sequential Agent Run returned no final Move.")
    if claimed.job_id is not None and claimed.job_id != job_id:
        raise AgentSessionConflict("sequential Agent Run completion identity drifted.")
    _require_proven_sequential_completion(
        app_home=app_home,
        response=response,
        invocation_id=invocation_id,
        execution_profile=claimed.execution_profile,
        bound_turn_id=claimed.turn_id,
    )
    if artifacts is None:
        artifact_drafts: tuple[AgentRunArtifactDraft, ...] = ()
    elif type(artifacts) is AgentRunArtifactPublication:
        artifact_drafts = artifacts.artifacts
    else:
        raise AgentSessionConflict("sequential Agent Run artifact output is invalid.")
    construction_provenance = None
    output_blocks = response.payload["output"]
    from branespace.app.services.agents.sessions.construction.execution import (
        ConstructedConversationOutput,
    )
    from branespace.app.services.agents.sessions.construction.review import (
        ConversationConstructionReviewError,
    )
    from branespace.data_layer.sqlite.agents.conversation_turns.run_limits import (
        read_sequential_conversation_run_limits,
    )
    from branespace.kernel.domain.agents.sessions.session_turns import (
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    )

    if claimed.execution_profile in {
        AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    }:
        with closing(connect_database(database_path(app_home))) as connection:
            selected = read_sequential_conversation_run_limits(connection, claimed=claimed)
        if (selected.response_operators is not None) != (
            type(_constructed_output) is ConstructedConversationOutput
        ):
            raise AgentSessionConflict("Selected response filters require admitted output custody.")
    if _constructed_output is not None:
        from branespace.app.services.agents.runs.function_tools.construction.execution import (
            ConstructedFunctionToolOutput,
        )

        if type(_constructed_output) not in {
            ConstructedFunctionToolOutput,
            ConstructedConversationOutput,
        }:
            raise AgentSessionConflict("constructed output custody is invalid.")
        try:
            output_blocks, construction_provenance = _constructed_output.claim(
                response=response, turn=claimed
            )
        except (ValueError, ConversationConstructionReviewError) as exc:
            # Lost presenter custody is a known pre-publication refusal. Keep
            # it inside the worker's settlement path without releasing output.
            raise AgentSessionConflict(
                "Constructed output authority is no longer current."
            ) from exc
    timestamp = _timestamp_milliseconds(clock())
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            events = SQLiteEventStore(connection)
            registry = _brane_registry(connection, transactions=transactions, events=events)
            turns = SQLiteAgentSessionTurnStore(connection)
            with transactions.transaction() as scope:
                current = turns.get(claimed.turn_id)
                if (
                    current is not None
                    and current.state is AgentSessionTurnState.CANCELLATION_REQUESTED
                ):
                    _require_current_generation(
                        current,
                        claimed=claimed,
                        generation_id=generation_id,
                    )
                    return _cancel_current_turn(
                        registry=registry,
                        scope=scope,
                        events=events,
                        turns=turns,
                        current=current,
                        timestamp=timestamp,
                        agent_run_invocation_id=invocation_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                        actor_id=actor_id,
                    )
                _require_current_claim(current, claimed=claimed, generation_id=generation_id)
                try:
                    stored_output = store_text_blocks_content(
                        app_home,
                        tuple(block["text"] for block in output_blocks),
                    )
                except MessageGraphWriteError as exc:
                    raise AgentSessionUnavailable(
                        "sequential Agent Run output could not be stored."
                    ) from exc
                try:
                    objects = LocalObjectStore(root=app_home / "objects")
                    stored_artifacts = tuple(
                        objects.put(draft.content) for draft in artifact_drafts
                    )
                except (OSError, ObjectStoreIntegrityError) as exc:
                    raise AgentSessionUnavailable(
                        "sequential Agent Run artifact output could not be stored."
                    ) from exc
                output = record_message_graph_in_current_transaction(
                    registry=registry,
                    scope=scope,
                    conversation_id=claimed.conversation_id,
                    content_object_id=stored_output.object_id.value,
                    content_size_bytes=stored_output.size_bytes,
                    actor_id=actor_id,
                )
                output_artifacts = _record_output_artifact_graphs(
                    registry=registry,
                    scope=scope,
                    turn_id=claimed.turn_id,
                    drafts=artifact_drafts,
                    stored_objects=stored_artifacts,
                    actor_id=actor_id,
                )
                _record_execution_relations(
                    registry=registry,
                    scope=scope,
                    turn_id=claimed.turn_id,
                    output_message_id=output.message_id,
                    job_id=job_id,
                    run_id=run_id,
                    move_id=move_id,
                    actor_id=actor_id,
                )
                if construction_provenance is not None:
                    from branespace.kernel.domain.tools.agent.authority.response_construction import (
                        CONSTRUCTION_EVENT,
                    )

                    events.append(
                        event_type=CONSTRUCTION_EVENT,
                        actor_id=actor_id,
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        payload={
                            **construction_provenance,
                            "output_message_id": output.message_id,
                        },
                    )
                event = events.append(
                    event_type=AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
                    actor_id=actor_id,
                    source=AGENT_SESSION_TURN_EVENT_SOURCE,
                    payload=turn_event_payload(
                        {
                            "turn_id": claimed.turn_id,
                            "conversation_id": claimed.conversation_id,
                            "output_message_id": output.message_id,
                            "output_content_object_id": output.content_object_id,
                            "agent_run_invocation_id": invocation_id,
                            "job_id": job_id,
                            "run_id": run_id,
                            "move_id": move_id,
                            "model_invocation_terminal_event_id": None,
                            "model_input_message_ids": [],
                            "output_artifacts": [
                                _output_artifact_event_payload(item) for item in output_artifacts
                            ],
                            "previous_revision": current.revision,
                        }
                    ),
                )
                return turns.mark_terminal(
                    turn_id=claimed.turn_id,
                    expected_revision=current.revision,
                    state=AgentSessionTurnState.COMPLETED,
                    event_id=event.id,
                    event_sequence=event.sequence,
                    reason_code="completed",
                    reason="Core completed the durable sequential turn.",
                    timestamp=timestamp,
                    agent_run_invocation_id=invocation_id,
                    job_id=job_id,
                    run_id=run_id,
                    move_id=move_id,
                    output_message_id=output.message_id,
                    output_content_object_id=output.content_object_id,
                )
    except AgentSessionError:
        raise
    except TransactionOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown("sequential turn completion outcome is unknown.") from exc
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("durable sequential turn could not be completed.") from exc
