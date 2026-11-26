"""Atomic publication of proven model and sequential turn results."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_OPERATION_ERRORS,
    _require_claimed_record,
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.lifecycle.sequential_completion import (
    SequentialCompletionProofUnavailable,
    require_function_tool_publication_receipt,
    require_proven_sequential_completion_in_storage,
    require_sequential_completion_execution_profile,
)
from branespace.app.services.agents.sessions.personal.sequential_completion import (
    publish_sequential_output_in_current_transaction,
    sequential_turn_session,
)
from branespace.app.services.agents.sessions.personal.storage import personal_operation
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactDraft,
    AgentRunArtifactPublication,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialContractValidationError,
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnRecord,
    validate_uuid,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)


def _require_proven_sequential_completion(
    *,
    app_home: Path,
    response: AgentRunSequentialResponse,
    invocation_id: str,
    execution_profile: str,
    bound_turn_id: str | None = None,
    storage,
    expected_history=None,
    scope=None,
):
    try:
        return require_proven_sequential_completion_in_storage(
            app_home=app_home,
            response=response,
            invocation_id=invocation_id,
            execution_profile=execution_profile,
            bound_turn_id=bound_turn_id,
            storage=storage,
            expected_history=expected_history,
            scope=scope,
        )
    except SequentialCompletionProofUnavailable as exc:
        raise AgentSessionConflict(str(exc)) from None


def _require_sequential_completion_execution_profile(execution_profile: str) -> None:
    try:
        require_sequential_completion_execution_profile(execution_profile)
    except SequentialCompletionProofUnavailable as exc:
        raise AgentSessionConflict(str(exc)) from None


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
    storage_provider,
    expected_history=None,
    queued_answer=None,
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
    if artifacts is None:
        artifact_drafts: tuple[AgentRunArtifactDraft, ...] = ()
    elif type(artifacts) is AgentRunArtifactPublication:
        artifact_drafts = artifacts.artifacts
    else:
        raise AgentSessionConflict("sequential Agent Run artifact output is invalid.")
    from branespace.app.services.agents.runs.function_tools.construction.execution import (
        ConstructedFunctionToolOutput,
    )

    if storage_provider is None:
        raise TypeError("Sequential completion requires selected storage.")
    provider = storage_provider
    construction_provenance = None
    output_blocks = response.payload["output"]
    from branespace.app.services.agents.sessions.construction.execution import (
        ConstructedConversationOutput,
    )
    from branespace.app.services.agents.sessions.construction.review import (
        ConversationConstructionReviewError,
    )
    from branespace.kernel.domain.agents.sessions.session_run_limits import (
        run_limits_from_accepted_event,
    )
    from branespace.kernel.domain.agents.sessions.session_turns import (
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    )

    if _constructed_output is not None:
        if type(_constructed_output) not in {
            ConstructedFunctionToolOutput,
            ConstructedConversationOutput,
        }:
            raise AgentSessionConflict("constructed output custody is invalid.")
        try:
            if type(_constructed_output) is ConstructedConversationOutput:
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
        with (
            personal_operation("durable sequential turn could not be completed."),
            sequential_turn_session(
                provider, claimed=claimed, expected_history=expected_history
            ) as context,
        ):
            if queued_answer is not None:
                from branespace.app.services.agents.sessions.personal.storage import (
                    PersonalTurnAccess,
                )

                if type(context.turns) is PersonalTurnAccess:
                    context.turns.queued_answer = queued_answer
            transactions, scope = context.session.transactions, context.scope
            checkpoint = transactions.phase_checkpoint(scope)
            run_rows = _require_proven_sequential_completion(
                app_home=app_home,
                response=response,
                invocation_id=invocation_id,
                execution_profile=claimed.execution_profile,
                bound_turn_id=claimed.turn_id,
                storage=context.session,
                expected_history=context.history,
                scope=context.scope,
            )
            if claimed.execution_profile in {
                AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
                AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
            }:
                selected = run_limits_from_accepted_event(
                    context.session.events.get_event(claimed.accepted_event_id), claimed=claimed
                )
                if (selected.response_operators is not None) != (
                    type(_constructed_output) is ConstructedConversationOutput
                ):
                    raise AgentSessionConflict(
                        "Selected response filters require admitted output custody."
                    )
            if type(_constructed_output) is ConstructedFunctionToolOutput:
                try:
                    output_blocks, construction_provenance = _constructed_output.claim(
                        response=response, turn=claimed, context=context
                    )
                except ValueError as exc:
                    raise AgentSessionConflict(
                        "Constructed output authority is no longer current."
                    ) from exc
            transactions.require_phase_unchanged(scope, checkpoint)
            terminal = publish_sequential_output_in_current_transaction(
                context,
                app_home=app_home,
                claimed=claimed,
                generation_id=generation_id,
                invocation_id=invocation_id,
                job_id=job_id,
                run_id=run_id,
                move_id=move_id,
                output_blocks=output_blocks,
                artifact_drafts=artifact_drafts,
                artifact_authority=lambda: (context.session.ownership, context.principal_scope),
                construction_provenance=construction_provenance,
                actor_id=actor_id,
                timestamp=timestamp,
            )
            if claimed.execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
                checkpoint = transactions.phase_checkpoint(scope)
                require_function_tool_publication_receipt(
                    context,
                    run_rows=run_rows,
                    claimed=claimed,
                    terminal=terminal,
                )
                transactions.require_phase_unchanged(scope, checkpoint)
            return terminal
    except AgentSessionError:
        raise
    except SequentialCompletionProofUnavailable as exc:
        raise AgentSessionConflict(str(exc)) from exc
    except (TransactionOutcomeUnknownError, TransactionCommittedCleanupError) as exc:
        raise AgentSessionOutcomeUnknown("sequential turn completion outcome is unknown.") from exc
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("durable sequential turn could not be completed.") from exc


def _selected_artifact_authority(session, conversation_id):
    principal = require_personal_scope(session)
    if session.conversations.get_private_session(conversation_id, principal) is None:
        raise AgentSessionUnavailable("Artifact publication conversation owner is unavailable.")
    return session.ownership, principal
