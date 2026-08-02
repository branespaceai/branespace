"""Public foreground execution seam for one prepared local CLI sequential Run.

The caller owns the mounted runtime, its operation scope, and the shared
process-gate generation for the complete call.  This module consumes one exact
prepared challenge, crosses the existing private production launch bridge
once, and returns either a content-free initial outcome without proven launch
custody or a fresh public projection in the execution-result schema.  It does
not mount, stop, retry, resume, or format a surface response.
"""

from __future__ import annotations

from contextlib import closing, suppress
from dataclasses import dataclass
from enum import StrEnum
from threading import Lock, get_ident
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.cancellation import (
    SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
    SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON,
    SequentialCancellationResult,
)
from branespace.app.services.agent_runs.sequential.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agent_runs.sequential.coordinator_results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agent_runs.sequential.initial_challenge import (
    SequentialRunInitialChallengeState,
    _present_and_initialize_local_cli_sequential_run,
)
from branespace.app.services.agent_runs.sequential.live_cancellation import (
    _create_sequential_agent_live_cancellation_control_slot,
    _SequentialAgentLiveCancellationControlSlot,
)
from branespace.app.services.agent_runs.sequential.preparation_results import (
    PreparedLocalCliSequentialRun,
)
from branespace.app.services.agent_runs.sequential.production_execution_preparation import (
    _claim_consumed_sequential_run_for_worker_launch,
    _launch_and_prepare_sequential_agent_run_execution,
)
from branespace.app.services.agent_runs.sequential.terminalization import (
    SequentialTerminalizationResult,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore

_LIVE_CANCELLATION_GUARD = object()
_LIVE_CANCELLATION_UNAVAILABLE = "foreground sequential Run cancellation is unavailable."
_WORKER_LAUNCH_UNAVAILABLE_REASON = "worker_launch_unavailable"
_WORKER_CUSTODY_UNPROVEN_REASON = "worker_custody_unproven"


class LocalCliSequentialRunInitialReason(StrEnum):
    """Closed reasons for an attempt that returned no launch custody."""

    APPROVAL_DENIED = "approval_denied"
    CHALLENGE_EXPIRED = "challenge_expired"
    CHALLENGE_ALREADY_DECIDED = "challenge_already_decided"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


_INITIAL_REASON_BY_STATE = {
    SequentialRunInitialChallengeState.DENIED: (LocalCliSequentialRunInitialReason.APPROVAL_DENIED),
    SequentialRunInitialChallengeState.EXPIRED: (
        LocalCliSequentialRunInitialReason.CHALLENGE_EXPIRED
    ),
    SequentialRunInitialChallengeState.ALREADY_DECIDED: (
        LocalCliSequentialRunInitialReason.CHALLENGE_ALREADY_DECIDED
    ),
    SequentialRunInitialChallengeState.UNAVAILABLE: (
        LocalCliSequentialRunInitialReason.UNAVAILABLE
    ),
    SequentialRunInitialChallengeState.OUTCOME_UNKNOWN: (
        LocalCliSequentialRunInitialReason.OUTCOME_UNKNOWN
    ),
}


@dataclass(frozen=True, slots=True)
class LocalCliSequentialRunInitialOutcome:
    """Sanitized result without a proven lifecycle identity or launch custody.

    ``OUTCOME_UNKNOWN`` does not prove that no lifecycle was committed and is
    never permission to retry the same prepared challenge.
    """

    state: SequentialRunInitialChallengeState
    reason: LocalCliSequentialRunInitialReason

    def __post_init__(self) -> None:
        if (
            type(self.state) is not SequentialRunInitialChallengeState
            or type(self.reason) is not LocalCliSequentialRunInitialReason
            or _INITIAL_REASON_BY_STATE.get(self.state) is not self.reason
        ):
            raise ValueError("local CLI sequential Run initial outcome is invalid.")


@dataclass(frozen=True, slots=True)
class SequentialAgentRunLiveCancellationRequestResult:
    """Content-free projection of one cross-thread live cancellation request."""

    state: str
    reason_code: str
    delegation_revision: int | None = None

    def __post_init__(self) -> None:
        valid = (
            (
                self.state == "revoked"
                and self.reason_code == "operator_cancelled"
                and type(self.delegation_revision) is int
                and self.delegation_revision >= 1
            )
            or (
                self.state == "unavailable"
                and self.reason_code == SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON
                and self.delegation_revision is None
            )
            or (
                self.state == "outcome_unknown"
                and self.reason_code == SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON
                and self.delegation_revision is None
            )
        )
        if not valid:
            raise ValueError("foreground sequential Run cancellation result is invalid.")


class SequentialAgentRunLiveCancellation:
    """One-use cross-thread cancellation handle for one foreground invocation.

    The invocation owner creates and binds the handle.  A different control
    thread may request the fixed ``operator_cancelled`` transition while the
    coordinator owns the exact live worker.  No private cancellation custody
    crosses this boundary.
    """

    __slots__ = (
        "__cancel_claimed",
        "__invocation_claimed",
        "__lock",
        "__owner_thread_id",
        "__slot",
    )

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _LIVE_CANCELLATION_GUARD:
            raise TypeError(_LIVE_CANCELLATION_UNAVAILABLE)
        self.__owner_thread_id = get_ident()
        self.__slot = _create_sequential_agent_live_cancellation_control_slot()
        self.__lock = Lock()
        self.__invocation_claimed = False
        self.__cancel_claimed = False

    def cancel(self) -> SequentialAgentRunLiveCancellationRequestResult:
        """Request operator cancellation from a non-owner control thread once."""

        with self.__lock:
            if get_ident() == self.__owner_thread_id or self.__cancel_claimed:
                return _cancellation_unavailable()
            self.__cancel_claimed = True
        try:
            control = self.__slot.wait_for_control(timeout_seconds=2.0)
        except Exception:
            return _cancellation_unavailable()
        try:
            result = control.cancel(reason_code="operator_cancelled")
        except Exception:
            return _cancellation_outcome_unknown()
        return _project_cancellation_result(result)

    def _claim_for_invocation(self) -> _SequentialAgentLiveCancellationControlSlot:
        with self.__lock:
            if get_ident() != self.__owner_thread_id or self.__invocation_claimed:
                raise RuntimeError(_LIVE_CANCELLATION_UNAVAILABLE)
            self.__invocation_claimed = True
            return self.__slot

    def __copy__(self) -> NoReturn:
        raise TypeError(_LIVE_CANCELLATION_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_LIVE_CANCELLATION_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_LIVE_CANCELLATION_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_LIVE_CANCELLATION_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<sequential agent live cancellation handle=redacted>"


type LocalCliSequentialRunForegroundResult = (
    LocalCliSequentialRunInitialOutcome | SequentialAgentRunExecutionResult
)


def create_sequential_agent_run_live_cancellation() -> SequentialAgentRunLiveCancellation:
    """Create one invocation-owner-affine foreground cancellation handle."""

    return SequentialAgentRunLiveCancellation(_guard=_LIVE_CANCELLATION_GUARD)


def invoke_prepared_memory_disabled_local_cli_sequential_run(
    *,
    prepared: PreparedLocalCliSequentialRun,
    computer_process_gates: ComputerExecutionProcessGates,
    live_cancellation: SequentialAgentRunLiveCancellation | None = None,
) -> LocalCliSequentialRunForegroundResult:
    """Present, initialize, launch, and execute one prepared foreground Run.

    The prepared owner and optional cancellation handle must belong to this
    thread.  The caller must keep their mounted runtime and runtime scope live,
    and remains solely responsible for process-gate and runtime shutdown.
    """

    if (
        type(prepared) is not PreparedLocalCliSequentialRun
        or type(computer_process_gates) is not ComputerExecutionProcessGates
        or (
            live_cancellation is not None
            and type(live_cancellation) is not SequentialAgentRunLiveCancellation
        )
    ):
        raise TypeError("foreground sequential Run invocation is invalid.")
    if prepared.prepare_result.plan.payload["memory_mode"] != "disabled":
        raise TypeError("foreground sequential Run invocation is invalid.")

    cancellation_slot = (
        None if live_cancellation is None else live_cancellation._claim_for_invocation()
    )
    try:
        app_home, challenge, binding, policy, limits = prepared._claim_for_presentation()
        if binding.payload["memory_mode"] != "disabled":
            raise RuntimeError("foreground sequential Run profile is unavailable.")
        initialized = _present_and_initialize_local_cli_sequential_run(
            app_home=app_home,
            prepared=challenge,
            binding=binding,
            computer_policy=policy,
            computer_limits=limits,
        )
        if initialized.state is not SequentialRunInitialChallengeState.INITIALIZED:
            return _initial_outcome(initialized.state)
        consumed = initialized.challenge
        live_custody = initialized.live_custody
        if consumed is None or live_custody is None:
            raise RuntimeError("foreground sequential Run initialization lost custody.")
        job_id = _required_identity(consumed.payload.get("job_id"))
        run_id = _required_identity(consumed.payload.get("run_id"))

        try:
            with closing(connect_existing_database(database_path(app_home))) as connection:
                launch_claim = _claim_consumed_sequential_run_for_worker_launch(live_custody)
                launched = _launch_and_prepare_sequential_agent_run_execution(
                    launch_claim=launch_claim,
                    computer_process_gates=computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                    vault=None,
                )
                if launched.state != "prepared" or launched.custody is None:
                    return _execution_result_from_launch(
                        launched,
                        job_id=job_id,
                        run_id=run_id,
                    )
                executed = SequentialAgentRunCoordinator(
                    _live_control_slot=cancellation_slot
                ).execute(launched.custody)
                return _project_execution_result(
                    executed,
                    job_id=job_id,
                    run_id=run_id,
                )
        except Exception:
            with suppress(BaseException):
                live_custody._revoke_before_worker_launch()
            return _worker_custody_unproven(job_id=job_id, run_id=run_id)
    finally:
        if cancellation_slot is not None:
            cancellation_slot._close_from_owner()


def _initial_outcome(
    state: SequentialRunInitialChallengeState,
) -> LocalCliSequentialRunInitialOutcome:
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
    """Drop private continuation custody and nested provider content."""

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


def _required_identity(value: object) -> str:
    if type(value) is not str or not value:
        raise RuntimeError("foreground sequential Run identity is unavailable.")
    return value


__all__ = (
    "LocalCliSequentialRunForegroundResult",
    "LocalCliSequentialRunInitialOutcome",
    "LocalCliSequentialRunInitialReason",
    "SequentialAgentRunLiveCancellation",
    "SequentialAgentRunLiveCancellationRequestResult",
    "create_sequential_agent_run_live_cancellation",
    "invoke_prepared_memory_disabled_local_cli_sequential_run",
)
