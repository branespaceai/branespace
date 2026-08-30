"""Terminal result construction for the sequential execution coordinator."""

from __future__ import annotations

from branespace.app.services.agent_runs.sequential.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agent_runs.sequential.coordinator_preparation import (
    _SequentialPreparedExecution,
)
from branespace.app.services.agent_runs.sequential.coordinator_results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agent_runs.sequential.memory_observation import (
    SequentialMemoryObservation,
)
from branespace.app.services.agent_runs.sequential.native_tool_callback import (
    SequentialImageDraftCustody,
)
from branespace.app.services.agent_runs.sequential.terminalization import (
    SequentialTerminalizationResult,
)
from branespace.kernel.domain.agents.agent_run_artifacts import (
    AgentRunNativeImageArtifactDrafts,
)


def _result_after_terminalization(
    *,
    prepared: _SequentialPreparedExecution,
    terminal: SequentialTerminalizationResult,
    observation: SequentialMemoryObservation,
    destination: object,
    image_drafts: SequentialImageDraftCustody | None,
) -> SequentialAgentRunExecutionResult:
    claim = prepared.session
    if terminal.state != "succeeded":
        _discard_image_drafts(image_drafts)
    if terminal.state in {"succeeded", "failed", "cancelled"}:
        try:
            observed = observation.observe_known_terminal(
                agent_terminal_state={
                    "succeeded": "completed",
                    "failed": "failed",
                    "cancelled": "cancelled",
                }[terminal.state]
            )
        except Exception:
            _discard_image_drafts(image_drafts)
            return SequentialAgentRunExecutionResult(
                state="outcome_unknown",
                reason_code="memory_observation_outcome_unknown",
                job_id=claim.job.id,
                run_id=claim.run.id,
                terminalization=terminal,
                _response_construction_destination=destination,
            )
        if observed.coordination_state == "unavailable":
            _discard_image_drafts(image_drafts)
            return SequentialAgentRunExecutionResult(
                state="unavailable",
                reason_code="memory_observation_unavailable",
                job_id=claim.job.id,
                run_id=claim.run.id,
                terminalization=terminal,
                observation=observed,
                _response_construction_destination=destination,
            )
        if observed.coordination_state == "outcome_unknown":
            _discard_image_drafts(image_drafts)
            return SequentialAgentRunExecutionResult(
                state="outcome_unknown",
                reason_code="memory_observation_outcome_unknown",
                job_id=claim.job.id,
                run_id=claim.run.id,
                terminalization=terminal,
                observation=observed,
                _response_construction_destination=destination,
            )
        if observed.coordination_state not in {"disabled", "recorded"}:
            _discard_image_drafts(image_drafts)
            return SequentialAgentRunExecutionResult(
                state="outcome_unknown",
                reason_code="memory_observation_outcome_unknown",
                job_id=claim.job.id,
                run_id=claim.run.id,
                terminalization=terminal,
                observation=observed,
                _response_construction_destination=destination,
            )
        generated_artifacts = AgentRunNativeImageArtifactDrafts()
        if terminal.state == "succeeded":
            try:
                generated_artifacts = (
                    AgentRunNativeImageArtifactDrafts()
                    if image_drafts is None
                    else image_drafts.claim_after_success()
                )
            except Exception:
                _discard_image_drafts(image_drafts)
                return SequentialAgentRunExecutionResult(
                    state="outcome_unknown",
                    reason_code="generated_artifact_custody_unavailable",
                    job_id=claim.job.id,
                    run_id=claim.run.id,
                    terminalization=terminal,
                    _response_construction_destination=destination,
                )
        return SequentialAgentRunExecutionResult(
            state=terminal.state,
            reason_code=terminal.reason_code,
            job_id=claim.job.id,
            run_id=claim.run.id,
            response=terminal.response if terminal.state == "succeeded" else None,
            terminalization=terminal,
            observation=observed,
            generated_artifacts=generated_artifacts,
            _response_construction_destination=destination,
        )
    if terminal.state == "outcome_unknown":
        return _unknown(
            prepared,
            observation,
            reason=terminal.reason_code,
            terminalization=terminal,
            destination=destination,
            image_drafts=image_drafts,
        )
    _discard_image_drafts(image_drafts)
    return SequentialAgentRunExecutionResult(
        state="unavailable",
        reason_code=terminal.reason_code,
        job_id=claim.job.id,
        run_id=claim.run.id,
        terminalization=terminal,
        _response_construction_destination=destination,
    )


def _unknown(
    prepared: _SequentialPreparedExecution,
    observation: SequentialMemoryObservation,
    *,
    reason: str,
    terminalization: SequentialTerminalizationResult | None = None,
    cancellation_continuation: SequentialCancellationResult | None = None,
    destination: object = None,
    image_drafts: SequentialImageDraftCustody | None,
) -> SequentialAgentRunExecutionResult:
    claim = prepared.session
    _discard_image_drafts(image_drafts)
    try:
        observed = observation.discard_for_unknown_agent_outcome()
    except Exception:
        observed = None
    return SequentialAgentRunExecutionResult(
        state="outcome_unknown",
        reason_code=reason,
        job_id=claim.job.id,
        run_id=claim.run.id,
        terminalization=terminalization,
        observation=observed,
        _cancellation_continuation=cancellation_continuation,
        _response_construction_destination=destination,
    )


def _discard_image_drafts(image_drafts: SequentialImageDraftCustody | None) -> None:
    if image_drafts is not None:
        image_drafts.discard()


__all__: tuple[str, ...] = ()
