"""Public foreground execution seam for one prepared local CLI sequential Run.

The caller owns the mounted runtime, its operation scope, shared process-gate
generation, and event reader for the complete call.  Mode-specific CLI
wrappers perform trusted presentation, then a mode-agnostic consumed-custody
tail crosses the existing private production launch bridge once.  This module
does not mount, stop, close borrowed resources, retry, resume, or format output.
"""

from __future__ import annotations

import logging
import traceback
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from threading import Event, Lock, get_ident
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.construction.production.coordinator_result_handoff import (
    _open_sequential_response_construction_coordinator_result_handoff,
)
from branespace.app.services.agents.runs.sequential.construction.production.thread_guard import (
    _open_sequential_response_construction_production_thread_guard,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
    _SequentialAgentRunExecutionCustody,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.production_preparation import (
    _claim_consumed_sequential_run_for_worker_launch,
    _launch_and_prepare_sequential_agent_run_execution,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _create_sequential_agent_live_cancellation_control_slot,
    _SequentialAgentLiveCancellationControlSlot,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation_contracts import (
    SequentialAgentRunLiveCancellationRequestResult,
)
from branespace.app.services.agents.runs.sequential.http.owner.coordinator_hooks import (
    _SequentialHttpCoordinatorHooks,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengeResult,
    SequentialRunInitialChallengeState,
    _present_and_initialize_local_cli_sequential_run,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.currentness import (
    SequentialRunConsumedLiveCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    PreparedLocalCliSequentialRun,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.kernel.services.agent_runs.fact_contracts import AgentRunEventReader

from .activity import (
    _require_sequential_agent_activity_sink,
    _SequentialAgentActivitySink,
)
from .projection import (
    _cancellation_outcome_unknown,
    _cancellation_unavailable,
    _execution_result_from_launch,
    _initial_outcome,
    _project_cancellation_result,
    _project_execution_result,
    _worker_custody_unproven,
)

_LIVE_CANCELLATION_GUARD = object()
_FOREGROUND_EXECUTION_GUARD = object()
_LIVE_CANCELLATION_UNAVAILABLE = "foreground sequential Run cancellation is unavailable."
_FOREGROUND_EXECUTION_UNAVAILABLE = "foreground sequential execution owner is unavailable."
_LOGGER = logging.getLogger(__name__)


class _SequentialAgentForegroundExecutionOwner:
    """One-use facade over one exactly configured ADR-123 coordinator."""

    __slots__ = (
        "_claimed",
        "_coordinator",
        "_lock",
        "_owner_thread_id",
        "_response_construction_custody",
        "_response_construction_coordinator_result_destination",
        "_response_construction_destination",
        "_response_construction_execution",
        "_response_construction_live_cancellation_slot",
        "_response_construction_published",
        "_response_construction_run_journal",
        "_response_construction_settlement_destination_id",
        "_response_construction_settlement_execution_id",
        "_response_construction_settlement_kind",
        "_response_construction_started",
        "_response_construction_thread_guard",
    )

    def __init__(
        self,
        *,
        _guard: object,
        cancellation_slot: _SequentialAgentLiveCancellationControlSlot | None,
        approval_presenter_factory: Callable[..., object] | None,
        live_control_ready: Callable[..., None] | None,
        model_input_capture=None,
    ) -> None:
        if (
            _guard is not _FOREGROUND_EXECUTION_GUARD
            or (
                cancellation_slot is not None
                and type(cancellation_slot) is not _SequentialAgentLiveCancellationControlSlot
            )
            or (approval_presenter_factory is None) != (live_control_ready is None)
            or (
                approval_presenter_factory is not None
                and (
                    cancellation_slot is None
                    or not callable(approval_presenter_factory)
                    or not callable(live_control_ready)
                )
            )
        ):
            raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE)
        self._coordinator = SequentialAgentRunCoordinator(
            _live_control_slot=cancellation_slot,
            model_input_capture=model_input_capture,
            _http_hooks=(
                None
                if approval_presenter_factory is None or live_control_ready is None
                else _SequentialHttpCoordinatorHooks(
                    approval_presenter_factory=approval_presenter_factory,
                    live_control_ready=live_control_ready,
                )
            ),
        )
        self._owner_thread_id = get_ident()
        self._lock = Lock()
        self._claimed = False
        self._response_construction_custody = None
        self._response_construction_coordinator_result_destination = (
            _open_sequential_response_construction_coordinator_result_handoff()
        )
        self._response_construction_destination = None
        self._response_construction_execution = None
        self._response_construction_live_cancellation_slot = cancellation_slot
        self._response_construction_published = False
        self._response_construction_run_journal = None
        self._response_construction_settlement_destination_id = None
        self._response_construction_settlement_execution_id = None
        self._response_construction_settlement_kind = None
        self._response_construction_started = False
        self._response_construction_thread_guard = (
            _open_sequential_response_construction_production_thread_guard()
        )

    def _run(
        self,
        custody: _SequentialAgentRunExecutionCustody,
    ) -> SequentialAgentRunExecutionResult:
        claimed = _foreground_execution_claim_attempt(self, custody)
        del self, custody
        if claimed is None:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        coordinator, exact_custody = claimed
        return coordinator.run(exact_custody)

    def _close_before_run(self) -> None:
        coordinator = _foreground_execution_close_attempt(self)
        del self
        if coordinator is None:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        slot = coordinator._live_control_slot
        if slot is not None:
            slot._close_from_owner()

    def _close_before_response_construction_run(self) -> None:
        """Idempotently retire one exact local.cli coordinator before it starts."""

        from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.foreground_prelaunch import (
            _close_local_cli_sequential_foreground_before_response_construction,
        )

        _close_local_cli_sequential_foreground_before_response_construction(self)

    def _retains_response_construction_cleanup_authority(self) -> bool:
        self._response_construction_thread_guard.require_current()
        with self._lock:
            self._response_construction_thread_guard.require_current()
            if get_ident() != self._owner_thread_id:
                raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
            kind = self._response_construction_settlement_kind
            if kind in {"outcome", "cleanup", "prelaunch_closed"}:
                return False
            return kind == "prelaunch_closing" or any(
                (
                    self._coordinator,
                    self._response_construction_custody,
                    self._response_construction_destination,
                )
            )

    def _require_exact_local_cli_owner(self) -> None:
        self._response_construction_thread_guard.require_current()
        with self._lock:
            self._response_construction_thread_guard.require_current()
            coordinator = self._coordinator
            slot = self._response_construction_live_cancellation_slot
            if (
                get_ident() != self._owner_thread_id
                or self._claimed
                or type(coordinator) is not SequentialAgentRunCoordinator
                or coordinator._live_control_slot is not slot
                or (
                    slot is not None
                    and (
                        type(slot) is not _SequentialAgentLiveCancellationControlSlot
                        or slot._owner_thread_id != self._owner_thread_id
                        or slot._state != "open"
                    )
                )
                or coordinator._http_hooks is not None
            ):
                raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None

    def _run_exact_response_construction_coordinator(
        self,
        *,
        coordinator: object,
        custody: object,
        destination: object,
    ) -> None:
        from branespace.app.services.agents.runs.sequential.construction.production.coordinator_result_handoff import (
            _SequentialResponseConstructionCoordinatorResultHandoff,
        )

        self._response_construction_thread_guard.require_current()
        with self._lock:
            self._response_construction_thread_guard.require_current()
            if (
                get_ident() != self._owner_thread_id
                or type(coordinator) is not SequentialAgentRunCoordinator
                or coordinator is not self._coordinator
                or type(custody) is not _SequentialAgentRunExecutionCustody
                or custody is not self._response_construction_custody
                or not self._claimed
                or not self._response_construction_started
                or type(destination) is not _SequentialResponseConstructionCoordinatorResultHandoff
                or destination is not self._response_construction_coordinator_result_destination
            ):
                raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        coordinator._run_for_response_construction(custody, destination=destination)

    def _require_coordinator_result_retained(self, *, source: object, claim: object) -> None:
        from ...construction.local_cli.publication.foreground_handoff import (
            _require_foreground_coordinator_result_retained,
        )

        _require_foreground_coordinator_result_retained(self, source=source, claim=claim)

    def _require_coordinator_result_absent(self, *, source: object) -> None:
        from ...construction.local_cli.publication.foreground_handoff import (
            _require_foreground_coordinator_result_absent,
        )

        _require_foreground_coordinator_result_absent(self, source=source)

    def _run_for_response_construction(
        self,
        prepared_owner: object,
        *,
        destination: object,
    ) -> None:
        from ...construction.local_cli.publication.foreground_handoff import (
            _run_foreground_response_construction_attempt,
        )

        _run_foreground_response_construction_attempt(
            self,
            prepared_owner=prepared_owner,
            destination=destination,
        )

    def _acknowledge_response_construction_outcome(
        self,
        *,
        destination: object,
        execution: SequentialAgentRunExecutionResult | None,
    ) -> None:
        from ...construction.local_cli.publication.foreground_handoff import (
            _acknowledge_foreground_response_construction_outcome,
        )

        _acknowledge_foreground_response_construction_outcome(
            self,
            destination=destination,
            execution=execution,
        )

    def _reconcile_response_construction_cleanup(
        self,
        *,
        prepared_owner: object,
        destination: object,
        source: object,
    ):
        from ...construction.local_cli.publication.foreground_handoff import (
            _reconcile_foreground_response_construction_cleanup,
        )

        return _reconcile_foreground_response_construction_cleanup(
            self,
            prepared_owner=prepared_owner,
            destination=destination,
            source=source,
        )

    def _acknowledge_response_construction_cleanup(
        self,
        *,
        destination: object,
    ) -> None:
        from ...construction.local_cli.publication.foreground_handoff import (
            _acknowledge_foreground_response_construction_cleanup,
        )

        _acknowledge_foreground_response_construction_cleanup(
            self,
            destination=destination,
        )

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<sequential agent foreground execution owner>"


def _open_sequential_agent_foreground_execution_owner(
    *,
    cancellation_slot: _SequentialAgentLiveCancellationControlSlot | None = None,
    approval_presenter_factory: Callable[..., object] | None = None,
    live_control_ready: Callable[..., None] | None = None,
    model_input_capture=None,
) -> _SequentialAgentForegroundExecutionOwner:
    owner = None
    with suppress(Exception):
        owner = _SequentialAgentForegroundExecutionOwner(
            _guard=_FOREGROUND_EXECUTION_GUARD,
            cancellation_slot=cancellation_slot,
            approval_presenter_factory=approval_presenter_factory,
            live_control_ready=live_control_ready,
            model_input_capture=model_input_capture,
        )
    cancellation_slot = None
    approval_presenter_factory = None
    live_control_ready = None
    if owner is None:
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    return owner


def _foreground_execution_claim_attempt(
    owner: object,
    custody: object,
) -> tuple[SequentialAgentRunCoordinator, _SequentialAgentRunExecutionCustody] | None:
    try:
        if (
            type(owner) is not _SequentialAgentForegroundExecutionOwner
            or type(custody) is not _SequentialAgentRunExecutionCustody
        ):
            return None
        with owner._lock:
            if get_ident() != owner._owner_thread_id or owner._claimed:
                return None
            coordinator = owner._coordinator
            if type(coordinator) is not SequentialAgentRunCoordinator:
                return None
            owner._claimed = True
            owner._coordinator = None
            return coordinator, custody
    except Exception:
        return None


def _foreground_execution_close_attempt(
    owner: object,
) -> SequentialAgentRunCoordinator | None:
    try:
        if type(owner) is not _SequentialAgentForegroundExecutionOwner:
            return None
        with owner._lock:
            if get_ident() != owner._owner_thread_id or owner._claimed:
                return None
            coordinator = owner._coordinator
            if type(coordinator) is not SequentialAgentRunCoordinator:
                return None
            owner._claimed = True
            owner._coordinator = None
            return coordinator
    except Exception:
        return None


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
    model_input_capture=None,
    activity_sink: _SequentialAgentActivitySink | None = None,
    output_workspace: AgentSessionOperationWorkspace | None = None,
) -> SequentialAgentRunExecutionResult:
    """Execute one already-validated custody with one owner-held control slot."""

    if (
        (approval_presenter_factory is None) != (live_control_ready is None)
        or (approval_presenter_factory is not None and not callable(approval_presenter_factory))
        or (live_control_ready is not None and not callable(live_control_ready))
        or (
            output_workspace is not None
            and type(output_workspace) is not AgentSessionOperationWorkspace
        )
    ):
        raise TypeError("foreground sequential HTTP ownership hooks are incomplete.")
    try:
        exact_activity_sink = _require_sequential_agent_activity_sink(activity_sink)
    except TypeError:
        raise TypeError("foreground sequential HTTP ownership hooks are incomplete.") from None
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
            model_input_capture=model_input_capture,
            _output_workspace=output_workspace,
            _http_hooks=(
                None
                if approval_presenter_factory is None or live_control_ready is None
                else _SequentialHttpCoordinatorHooks(
                    approval_presenter_factory=approval_presenter_factory,
                    live_control_ready=live_control_ready,
                )
            ),
        ).run(launched.custody, activity_sink=exact_activity_sink)
        return _project_execution_result(
            executed,
            job_id=job_id,
            run_id=run_id,
        )
    except Exception as error:
        _LOGGER.error(
            "Sequential Agent Run foreground execution failed after durable claim; "
            "exception_type=%s traceback_frames=%s",
            type(error).__name__,
            tuple(
                (frame.filename, frame.lineno, frame.name)
                for frame in traceback.extract_tb(error.__traceback__)
            ),
        )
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
