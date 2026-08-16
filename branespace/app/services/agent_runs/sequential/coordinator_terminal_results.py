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
from branespace.app.services.agent_runs.sequential.terminalization import (
    SequentialTerminalizationResult,
)


def _result_after_terminalization(
    *,
    prepared: _SequentialPreparedExecution,
    terminal: SequentialTerminalizationResult,
    observation: SequentialMemoryObservation,
    destination: object,
) -> SequentialAgentRunExecutionResult:
    claim = prepared.session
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
            return SequentialAgentRunExecutionResult(
                state="outcome_unknown",
                reason_code="memory_observation_outcome_unknown",
                job_id=claim.job.id,
                run_id=claim.run.id,
                terminalization=terminal,
                _response_construction_destination=destination,
            )
        if observed.coordination_state == "unavailable":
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
            return SequentialAgentRunExecutionResult(
                state="outcome_unknown",
                reason_code="memory_observation_outcome_unknown",
                job_id=claim.job.id,
                run_id=claim.run.id,
                terminalization=terminal,
                observation=observed,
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
            _response_construction_destination=destination,
        )
    if terminal.state == "outcome_unknown":
        return _unknown(
            prepared,
            observation,
            reason=terminal.reason_code,
            terminalization=terminal,
            destination=destination,
        )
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
) -> SequentialAgentRunExecutionResult:
    claim = prepared.session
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


__all__: tuple[str, ...] = ()
