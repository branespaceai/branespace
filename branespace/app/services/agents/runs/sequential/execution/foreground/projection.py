"""Content-free projections for the foreground sequential Run facade."""

from __future__ import annotations

from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
    SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON,
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation_contracts import (
    SequentialAgentRunLiveCancellationRequestResult,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialTerminalizationResult,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunNativeImageArtifactDrafts,
)

_WORKER_LAUNCH_UNAVAILABLE_REASON = "worker_launch_unavailable"
_WORKER_CUSTODY_UNPROVEN_REASON = "worker_custody_unproven"


def _initial_outcome(state: object):
    from .execution import (
        _INITIAL_REASON_BY_STATE,
        LocalCliSequentialRunInitialOutcome,
    )

    try:
        reason = _INITIAL_REASON_BY_STATE[state]
    except KeyError, TypeError:
        raise RuntimeError("foreground sequential Run initial outcome is unavailable.") from None
    return LocalCliSequentialRunInitialOutcome(state=state, reason=reason)


def _execution_result_from_launch(
    launched: object,
    *,
    job_id: str,
    run_id: str,
) -> SequentialAgentRunExecutionResult:
    state = getattr(launched, "state", None)
    terminalization = getattr(launched, "terminalization", None)
    observation = getattr(launched, "observation", None)
    if state == "failed" and terminalization is not None:
        reason_code = terminalization.reason_code
    elif state == "unavailable":
        reason_code = (
            terminalization.reason_code
            if terminalization is not None
            else _WORKER_LAUNCH_UNAVAILABLE_REASON
        )
    elif state == "outcome_unknown":
        reason_code = _WORKER_CUSTODY_UNPROVEN_REASON
    else:
        return _worker_custody_unproven(job_id=job_id, run_id=run_id)
    return SequentialAgentRunExecutionResult(
        state=state,
        reason_code=reason_code,
        job_id=job_id,
        run_id=run_id,
        terminalization=_content_free_terminalization(terminalization),
        observation=observation,
    )


def _project_execution_result(
    value: object,
    *,
    job_id: str,
    run_id: str,
) -> SequentialAgentRunExecutionResult:
    if (
        type(value) is not SequentialAgentRunExecutionResult
        or value.job_id != job_id
        or value.run_id != run_id
    ):
        return _worker_custody_unproven(job_id=job_id, run_id=run_id)
    try:
        terminalization = _content_free_terminalization(value.terminalization)
        return SequentialAgentRunExecutionResult(
            state=value.state,
            reason_code=value.reason_code,
            job_id=job_id,
            run_id=run_id,
            response=value.response if value.state == "succeeded" else None,
            terminalization=terminalization,
            observation=value.observation,
            generated_artifacts=(
                value.generated_artifacts
                if value.state == "succeeded"
                else AgentRunNativeImageArtifactDrafts()
            ),
        )
    except Exception:
        return _worker_custody_unproven(job_id=job_id, run_id=run_id)


def _content_free_terminalization(
    value: SequentialTerminalizationResult | None,
) -> SequentialTerminalizationResult | None:
    if value is None:
        return None
    if type(value) is not SequentialTerminalizationResult:
        raise TypeError("foreground sequential Run terminal evidence is unavailable.")
    return SequentialTerminalizationResult(
        state=value.state,
        reason_code=value.reason_code,
        response=None,
        terminal_event_id=value.terminal_event_id,
        delegation_revision=value.delegation_revision,
    )


def _worker_custody_unproven(
    *,
    job_id: str,
    run_id: str,
) -> SequentialAgentRunExecutionResult:
    return SequentialAgentRunExecutionResult(
        state="outcome_unknown",
        reason_code=_WORKER_CUSTODY_UNPROVEN_REASON,
        job_id=job_id,
        run_id=run_id,
    )


def _project_cancellation_result(
    value: object,
) -> SequentialAgentRunLiveCancellationRequestResult:
    if type(value) is not SequentialCancellationResult:
        return _cancellation_unavailable()
    if (
        value.state == "revoked"
        and value.reason_code == "operator_cancelled"
        and type(value.delegation_revision) is int
        and value.delegation_revision >= 1
    ):
        return SequentialAgentRunLiveCancellationRequestResult(
            state="revoked",
            reason_code=value.reason_code,
            delegation_revision=value.delegation_revision,
        )
    if (
        value.state == "outcome_unknown"
        and value.reason_code == SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON
        and (
            value.delegation_revision is None
            or (type(value.delegation_revision) is int and value.delegation_revision >= 1)
        )
    ):
        return SequentialAgentRunLiveCancellationRequestResult(
            state="outcome_unknown",
            reason_code=value.reason_code,
        )
    return _cancellation_unavailable()


def _cancellation_unavailable() -> SequentialAgentRunLiveCancellationRequestResult:
    return SequentialAgentRunLiveCancellationRequestResult(
        state="unavailable",
        reason_code=SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON,
    )


def _cancellation_outcome_unknown() -> SequentialAgentRunLiveCancellationRequestResult:
    return SequentialAgentRunLiveCancellationRequestResult(
        state="outcome_unknown",
        reason_code=SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
    )


__all__: tuple[str, ...] = ()
