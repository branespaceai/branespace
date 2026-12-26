"""Terminal result construction for the sequential execution coordinator."""

from __future__ import annotations

from branespace.app.services.agents.runs.sequential.callbacks.native.custody import (
    SequentialImageDraftCustody,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialTerminalizationResult,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SequentialMemoryObservation,
    SequentialMemoryObservationResult,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunNativeImageArtifactDrafts,
)

from .preparation import (
    _SequentialPreparedExecution,
)
from .results import (
    SequentialAgentRunExecutionResult,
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
        return _known_terminal_result(
            claim=claim,
            terminal=terminal,
            observation=observation,
            destination=destination,
            image_drafts=image_drafts,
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


def _known_terminal_result(
    *,
    claim,
    terminal: SequentialTerminalizationResult,
    observation: SequentialMemoryObservation | None,
    image_drafts: SequentialImageDraftCustody | None,
    destination: object = None,
) -> SequentialAgentRunExecutionResult:
    """Preserve known Run truth while requiring its post-terminal coordination."""
    if terminal.state not in {"succeeded", "failed", "cancelled"}:
        raise ValueError("known terminal result requires exact terminalization.")
    if terminal.state != "succeeded":
        _discard_image_drafts(image_drafts)

    def coordination_failure(
        state: str, reason_code: str, observed: SequentialMemoryObservationResult | None = None
    ) -> SequentialAgentRunExecutionResult:
        _discard_image_drafts(image_drafts)
        return SequentialAgentRunExecutionResult(
            state=state,
            reason_code=reason_code,
            job_id=claim.job.id,
            run_id=claim.run.id,
            terminalization=terminal,
            observation=observed,
            _response_construction_destination=destination,
        )

    try:
        agent_state = "completed" if terminal.state == "succeeded" else terminal.state
        observed = (
            observation.observe_known_terminal(agent_terminal_state=agent_state)
            if observation is not None
            else SequentialMemoryObservationResult(
                agent_terminal_state=agent_state,
                observation_lane_state="disabled",
                coordination_state="disabled",
            )
        )
    except Exception:
        return coordination_failure("outcome_unknown", "memory_observation_outcome_unknown")
    if observed.coordination_state == "unavailable":
        return coordination_failure("unavailable", "memory_observation_unavailable", observed)
    if observed.coordination_state not in {"disabled", "recorded"}:
        return coordination_failure(
            "outcome_unknown", "memory_observation_outcome_unknown", observed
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
            return coordination_failure("outcome_unknown", "generated_artifact_custody_unavailable")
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
