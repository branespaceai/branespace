"""Public foreground execution seam for one prepared local CLI sequential Run.

The caller owns the mounted runtime, its operation scope, shared process-gate
generation, and event reader for the complete call.  Mode-specific CLI
wrappers perform trusted presentation, then a mode-agnostic consumed-custody
tail crosses the existing private production launch bridge once.  This module
does not mount, stop, close borrowed resources, retry, resume, or format a
surface response.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from threading import Event, Lock, get_ident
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
from branespace.app.services.agent_runs.sequential.http_coordinator_hooks import (
    _SequentialHttpCoordinatorHooks,
)
from branespace.app.services.agent_runs.sequential.initial_challenge import (
    SequentialRunInitialChallengeResult,
    SequentialRunInitialChallengeState,
    _present_and_initialize_local_cli_sequential_run,
)
from branespace.app.services.agent_runs.sequential.initial_currentness import (
    SequentialRunConsumedLiveCustody,
)
from branespace.app.services.agent_runs.sequential.live_cancellation import (
    _create_sequential_agent_live_cancellation_control_slot,
    _SequentialAgentLiveCancellationControlSlot,
)
from branespace.app.services.agent_runs.sequential.live_cancellation_contracts import (
    SequentialAgentRunLiveCancellationRequestResult,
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
from branespace.kernel.services.agent_runs.fact_contracts import AgentRunEventReader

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
            self.__slot._claim_interrupt_request_from_nonowner()
        except BaseException:
            return _cancellation_unavailable()
        try:
            control = self.__slot._wait_until_owner_settles()
        except BaseException:
            projected = _cancellation_unavailable()
        else:
            try:
                result = control.cancel(reason_code="operator_cancelled")
            except BaseException:
                projected = _cancellation_outcome_unknown()
            else:
                try:
                    projected = _project_cancellation_result(result)
                except BaseException:
                    projected = _cancellation_outcome_unknown()
        try:
            self.__slot._publish_interrupt_resolution_from_nonowner(projected)
        except BaseException:
            return _cancellation_outcome_unknown()
        return projected

    def interrupt_event_for_owner(self) -> Event:
        """Return the exact operation Event used by SIGINT and TTY approval."""

        return self.__slot._interrupt_event_from_owner()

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
    event_reader: AgentRunEventReader,
    live_cancellation: SequentialAgentRunLiveCancellation | None = None,
    on_live_custody: Callable[[], None] | None = None,
) -> LocalCliSequentialRunForegroundResult:
    """Present, initialize, launch, and execute one Memory-disabled Run."""

    return _invoke_prepared_local_cli_sequential_run(
        prepared=prepared,
        expected_memory_mode="disabled",
        computer_process_gates=computer_process_gates,
        event_reader=event_reader,
        live_cancellation=live_cancellation,
        on_live_custody=on_live_custody,
    )


def invoke_prepared_memory_bound_local_cli_sequential_run(
    *,
    prepared: PreparedLocalCliSequentialRun,
    computer_process_gates: ComputerExecutionProcessGates,
    event_reader: AgentRunEventReader,
    live_cancellation: SequentialAgentRunLiveCancellation | None = None,
    on_live_custody: Callable[[], None] | None = None,
) -> LocalCliSequentialRunForegroundResult:
    """Present, initialize, launch, and execute one correlated-Memory Run."""

    return _invoke_prepared_local_cli_sequential_run(
        prepared=prepared,
        expected_memory_mode="bound",
        computer_process_gates=computer_process_gates,
        event_reader=event_reader,
        live_cancellation=live_cancellation,
        on_live_custody=on_live_custody,
    )


def _invoke_prepared_local_cli_sequential_run(
    *,
    prepared: PreparedLocalCliSequentialRun,
    expected_memory_mode: str,
    computer_process_gates: ComputerExecutionProcessGates,
    event_reader: AgentRunEventReader,
    live_cancellation: SequentialAgentRunLiveCancellation | None,
    on_live_custody: Callable[[], None] | None,
) -> LocalCliSequentialRunForegroundResult:
    """Perform the TTY phase before transferring into live cancellation.

    The prepared owner and optional cancellation handle must belong to this
    thread.  The caller must keep its mounted runtime and runtime scope live,
    and remains solely responsible for reader, process-gate, and runtime
    shutdown.
    """

    _require_foreground_execution_inputs(
        computer_process_gates=computer_process_gates,
        event_reader=event_reader,
        live_cancellation=live_cancellation,
    )
    if on_live_custody is not None and not callable(on_live_custody):
        raise TypeError("foreground sequential Run live-custody hook is invalid.")
    if (
        type(prepared) is not PreparedLocalCliSequentialRun
        or expected_memory_mode not in {"disabled", "bound"}
        or prepared.prepare_result.plan.payload["memory_mode"] != expected_memory_mode
    ):
        raise TypeError("foreground sequential Run invocation is invalid.")

    cancellation_slot = (
        None if live_cancellation is None else live_cancellation._claim_for_invocation()
    )
    try:
        app_home, challenge, binding, policy, limits = prepared._claim_for_presentation()
        if binding.payload["memory_mode"] != expected_memory_mode:
            raise RuntimeError("foreground sequential Run profile is unavailable.")
        initialized = _present_and_initialize_local_cli_sequential_run(
            app_home=app_home,
            prepared=challenge,
            binding=binding,
            computer_policy=policy,
            computer_limits=limits,
            on_live_custody=on_live_custody,
        )
        if type(initialized) is not SequentialRunInitialChallengeResult:
            raise RuntimeError("foreground sequential Run initialization is unavailable.")
        if initialized.state is not SequentialRunInitialChallengeState.INITIALIZED:
            return _initial_outcome(initialized.state)
        consumed = initialized.challenge
        live_custody = initialized.live_custody
        if consumed is None or live_custody is None:
            raise RuntimeError("foreground sequential Run initialization lost custody.")
        return _execute_consumed_sequential_agent_run_foreground(
            live_custody=live_custody,
            computer_process_gates=computer_process_gates,
            event_reader=event_reader,
            cancellation_slot=cancellation_slot,
        )
    finally:
        if cancellation_slot is not None:
            cancellation_slot._close_from_owner()


def execute_consumed_sequential_agent_run_foreground(
    *,
    live_custody: SequentialRunConsumedLiveCustody,
    computer_process_gates: ComputerExecutionProcessGates,
    event_reader: AgentRunEventReader,
    live_cancellation: SequentialAgentRunLiveCancellation | None = None,
) -> SequentialAgentRunExecutionResult:
    """Launch and execute one exact consumed custody without selecting a mode.

    The caller keeps the reader, runtime, scope, gates, and sealed vault live
    until this synchronous call returns.  This tail claims no TTY presenter and
    is therefore reusable only after a surface has produced exact consumed
    custody.
    """

    _require_foreground_execution_inputs(
        computer_process_gates=computer_process_gates,
        event_reader=event_reader,
        live_cancellation=live_cancellation,
    )
    if type(live_custody) is not SequentialRunConsumedLiveCustody:
        raise TypeError("foreground sequential Run invocation is invalid.")
    cancellation_slot = None
    try:
        cancellation_slot = (
            None if live_cancellation is None else live_cancellation._claim_for_invocation()
        )
        return _execute_consumed_sequential_agent_run_foreground(
            live_custody=live_custody,
            computer_process_gates=computer_process_gates,
            event_reader=event_reader,
            cancellation_slot=cancellation_slot,
        )
    finally:
        if cancellation_slot is not None:
            cancellation_slot._close_from_owner()


def _execute_consumed_sequential_agent_run_foreground(
    *,
    live_custody: SequentialRunConsumedLiveCustody,
    computer_process_gates: ComputerExecutionProcessGates,
    event_reader: AgentRunEventReader,
    cancellation_slot: _SequentialAgentLiveCancellationControlSlot | None,
    approval_presenter_factory: Callable[..., object] | None = None,
    live_control_ready: Callable[..., None] | None = None,
) -> SequentialAgentRunExecutionResult:
    """Execute one already-validated custody with one owner-held control slot."""

    if (
        (approval_presenter_factory is None) != (live_control_ready is None)
        or (approval_presenter_factory is not None and not callable(approval_presenter_factory))
        or (live_control_ready is not None and not callable(live_control_ready))
    ):
        raise TypeError("foreground sequential HTTP ownership hooks are incomplete.")
    job_id: str | None = None
    run_id: str | None = None
    try:
        launch_claim = _claim_consumed_sequential_run_for_worker_launch(live_custody)
        job_id, run_id = launch_claim._lifecycle_identity()
        launched = _launch_and_prepare_sequential_agent_run_execution(
            launch_claim=launch_claim,
            computer_process_gates=computer_process_gates,
            event_reader=event_reader,
        )
        if launched.state != "prepared" or launched.custody is None:
            return _execution_result_from_launch(
                launched,
                job_id=job_id,
                run_id=run_id,
            )
        executed = SequentialAgentRunCoordinator(
            _live_control_slot=cancellation_slot,
            _http_hooks=(
                None
                if approval_presenter_factory is None or live_control_ready is None
                else _SequentialHttpCoordinatorHooks(
                    approval_presenter_factory=approval_presenter_factory,
                    live_control_ready=live_control_ready,
                )
            ),
        ).run(launched.custody)
        return _project_execution_result(
            executed,
            job_id=job_id,
            run_id=run_id,
        )
    except Exception:
        with suppress(BaseException):
            live_custody._revoke_before_worker_launch()
        if job_id is None or run_id is None:
            raise RuntimeError("foreground sequential Run launch custody is unavailable.") from None
        return _worker_custody_unproven(job_id=job_id, run_id=run_id)


def _open_sequential_http_live_execution_slot() -> _SequentialAgentLiveCancellationControlSlot:
    """Keep private cancellation-slot minting owned by the foreground facade."""

    return _create_sequential_agent_live_cancellation_control_slot()


def _require_foreground_execution_inputs(
    *,
    computer_process_gates: object,
    event_reader: object,
    live_cancellation: object,
) -> None:
    if (
        type(computer_process_gates) is not ComputerExecutionProcessGates
        or not callable(getattr(event_reader, "get_event", None))
        or not callable(getattr(event_reader, "list_events_by_type", None))
        or (
            live_cancellation is not None
            and type(live_cancellation) is not SequentialAgentRunLiveCancellation
        )
    ):
        raise TypeError("foreground sequential Run invocation is invalid.")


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


__all__ = (
    "LocalCliSequentialRunForegroundResult",
    "LocalCliSequentialRunInitialOutcome",
    "LocalCliSequentialRunInitialReason",
    "SequentialAgentRunLiveCancellation",
    "SequentialAgentRunLiveCancellationRequestResult",
    "create_sequential_agent_run_live_cancellation",
    "execute_consumed_sequential_agent_run_foreground",
    "invoke_prepared_memory_bound_local_cli_sequential_run",
    "invoke_prepared_memory_disabled_local_cli_sequential_run",
)
