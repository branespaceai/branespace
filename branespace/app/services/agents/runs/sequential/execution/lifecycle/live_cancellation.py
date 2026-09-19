"""Private live-process cancellation control for one ADR-123 sequential Run."""

from __future__ import annotations

import math
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from threading import Condition, Event, Lock, get_ident
from time import monotonic
from typing import TYPE_CHECKING, Any, NoReturn

from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    SequentialAgentExecutionCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.execution.host.session import (
    SequentialAgentWorkerHostSession,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    SequentialAgentRunTerminalIntegrityFence,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialAgentRunTerminalizer,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.delegations.computer_operation_approvals import (
    SQLiteSequentialComputerOperationApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.computer_executions.sequential_operations import (
    SQLiteSequentialRunComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService

from .cancellation import (
    SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
    SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON,
    SequentialAgentRunCancellationCoordinator,
    SequentialCancellationResult,
)
from .cancellation_integrity import (
    SequentialAgentRunCancellationIntegrityFence,
)
from .live_cancellation_contracts import (
    SequentialAgentRunLiveCancellationRequestResult,
)

if TYPE_CHECKING:
    from branespace.app.services.agents.runs.function_tools.execution.currentness import (
        FunctionToolRunCurrentness,
    )


_CONTROL_GUARD = object()
_SLOT_GUARD = object()
_CONTROL_WAIT_MAX_SECONDS = 2.0
_CANCELLATION_REASONS = frozenset(
    {"operator_cancelled", "outer_authority_revoked", "host_shutdown"}
)
_NO_EFFECT_RESULT_STATES = frozenset(
    {"already_terminal", "cancellation_in_progress", "revision_conflict", "unavailable"}
)
_CONTROL_UNAVAILABLE = "sequential agent live cancellation is unavailable."


class SequentialAgentLiveCancellationUnavailable(RuntimeError):
    """The exact process-local cancellation owner is no longer callable."""


class _SequentialAgentLiveCancellationControlSlot:
    """One-use control publication plus one exact operator-interrupt Event."""

    __slots__ = (
        "_condition",
        "_control",
        "_interrupt_event",
        "_interrupt_claimant_thread_id",
        "_interrupt_resolution",
        "_lock",
        "_owner_thread_id",
        "_state",
    )

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _SLOT_GUARD:
            raise TypeError("live cancellation slot must be locally created.")
        self._owner_thread_id = get_ident()
        self._lock = Lock()
        self._condition = Condition(self._lock)
        self._interrupt_event = Event()
        self._interrupt_claimant_thread_id: int | None = None
        self._interrupt_resolution: SequentialAgentRunLiveCancellationRequestResult | None = None
        self._state = "open"
        self._control: _SequentialAgentRunLiveCancellationControl | None = None

    def _publish_from_owner(
        self,
        control: _SequentialAgentRunLiveCancellationControl,
    ) -> None:
        if (
            get_ident() != self._owner_thread_id
            or type(control) is not _SequentialAgentRunLiveCancellationControl
        ):
            raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
        with self._lock:
            if self._state != "open" or self._control is not None:
                raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
            self._control = control
            self._state = "published"
            self._condition.notify_all()

    def _interrupt_event_from_owner(self) -> Event:
        """Return the exact per-operation interrupt Event to its owner thread."""

        if get_ident() != self._owner_thread_id:
            raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
        return self._interrupt_event

    def _publish_interrupt_resolution_from_nonowner(
        self,
        result: SequentialAgentRunLiveCancellationRequestResult,
    ) -> None:
        """Publish the exact sanitized cancellation result after its durable attempt."""

        claimant_thread_id = get_ident()
        if (
            claimant_thread_id == self._owner_thread_id
            or type(result) is not SequentialAgentRunLiveCancellationRequestResult
        ):
            raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
        with self._condition:
            if (
                self._interrupt_claimant_thread_id != claimant_thread_id
                or self._interrupt_resolution is not None
            ):
                raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
            self._interrupt_resolution = result
            self._condition.notify_all()

    def _claim_interrupt_request_from_nonowner(self) -> None:
        """Bind settlement publication to the exact one-use requester thread."""

        claimant_thread_id = get_ident()
        if claimant_thread_id == self._owner_thread_id:
            raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
        with self._condition:
            if self._interrupt_claimant_thread_id is not None:
                raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
            self._interrupt_claimant_thread_id = claimant_thread_id

    def _wait_for_interrupt_resolution_from_owner(
        self,
    ) -> SequentialAgentRunLiveCancellationRequestResult:
        """Hold an interrupted owner prompt until the control request settles."""

        if get_ident() != self._owner_thread_id or not self._interrupt_event.is_set():
            raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
        with self._condition:
            while self._interrupt_resolution is None and self._state != "closed":
                self._condition.wait()
            result = self._interrupt_resolution
            if type(result) is not SequentialAgentRunLiveCancellationRequestResult:
                raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
            return result

    def wait_for_control(
        self,
        *,
        timeout_seconds: float = _CONTROL_WAIT_MAX_SECONDS,
    ) -> _SequentialAgentRunLiveCancellationControl:
        timeout = _require_wait_timeout(timeout_seconds)
        if get_ident() == self._owner_thread_id:
            raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
        deadline = monotonic() + timeout
        with self._condition:
            while self._state == "open":
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
                self._condition.wait(timeout=remaining)
            control = self._control
            if (
                self._state != "published"
                or type(control) is not _SequentialAgentRunLiveCancellationControl
            ):
                raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
            self._control = None
            self._state = "claimed"
            return control

    def _wait_until_owner_settles(self) -> _SequentialAgentRunLiveCancellationControl:
        """Wait until the owner publishes exact control or closes the slot.

        Public foreground interruption uses this path after consumed custody
        exists.  A launch or handshake longer than the private bounded polling
        interval must not consume the one cancellation request prematurely.
        """

        if get_ident() == self._owner_thread_id:
            raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
        with self._condition:
            while self._state == "open":
                self._condition.wait()
            control = self._control
            if (
                self._state != "published"
                or type(control) is not _SequentialAgentRunLiveCancellationControl
            ):
                raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
            self._control = None
            self._state = "claimed"
            return control

    def _close_from_owner(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
        with self._lock:
            if self._state == "closed":
                self._condition.notify_all()
                return
            self._control = None
            self._state = "closed"
            self._condition.notify_all()

    def __repr__(self) -> str:
        return "<sequential agent live cancellation control slot>"

    def __copy__(self) -> NoReturn:
        raise TypeError("live cancellation slot is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("live cancellation slot is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("live cancellation slot is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("live cancellation slot is nonserializable.")


class _SequentialAgentRunLiveCancellationControl:
    """Serialized bridge consumed only by destructive or uncertain cancellation."""

    __slots__ = (
        "_app_home",
        "_currentness",
        "_delegation",
        "_host_session",
        "_lock",
        "_used",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        host_session: SequentialAgentWorkerHostSession,
        currentness: SequentialAgentExecutionCurrentnessCustody,
        delegation: SequentialRunDelegation,
        _guard: object,
    ) -> None:
        if _guard is not _CONTROL_GUARD:
            raise TypeError("live cancellation control must be coordinator-minted.")
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )
        from branespace.app.services.agents.runs.function_tools.execution.host_session import (
            FunctionToolWorkerHostSession,
        )

        function_tools = type(currentness) is FunctionToolRunCurrentness
        home = resolve_home(app_home)
        if (
            type(host_session)
            is not (
                FunctionToolWorkerHostSession
                if function_tools
                else SequentialAgentWorkerHostSession
            )
            or not function_tools
            and type(currentness) is not SequentialAgentExecutionCurrentnessCustody
            or type(delegation) is not SequentialRunDelegation
            or function_tools
            and host_session._currentness is not currentness
        ):
            raise TypeError("live cancellation control affinity is invalid.")
        try:
            captured_home = (
                currentness._profile.home
                if function_tools
                else object.__getattribute__(currentness, "_app_home")
            )
            captured_job = object.__getattribute__(currentness, "_job")
            captured_run = object.__getattribute__(currentness, "_run")
            captured_delegation = object.__getattribute__(currentness, "_delegation")
            captured_worker_generation = object.__getattribute__(
                currentness,
                "_worker_generation" if function_tools else "_worker_generation_id",
            )
        except Exception:
            raise TypeError("live cancellation control affinity is invalid.") from None
        if (
            captured_home != home
            or captured_run is not object.__getattribute__(host_session, "_run")
            or captured_delegation is not delegation
            or captured_job.id != delegation.scope.job_id
            or captured_run.id != delegation.scope.run_id
            or host_session.run_id != captured_run.id
            or host_session.host_generation_id
            != (
                currentness._binding.payload["host_generation_id"]
                if function_tools
                else currentness.host_generation_id
            )
            or host_session.worker_generation_id != captured_worker_generation
            or host_session.worker_session.worker_generation_id != captured_worker_generation
        ):
            raise TypeError("live cancellation control affinity is invalid.")
        self._app_home = home
        self._host_session = host_session
        self._currentness = currentness
        self._delegation = delegation
        self._lock = Lock()
        self._used = False

    @property
    def app_home(self) -> Path:
        return self._app_home

    @property
    def job_id(self) -> str:
        return self._delegation.scope.job_id

    @property
    def run_id(self) -> str:
        return self._delegation.scope.run_id

    @property
    def delegation_id(self) -> str:
        return self._delegation.delegation_id

    @property
    def host_generation_id(self) -> str:
        return self._host_session.host_generation_id

    @property
    def worker_generation_id(self) -> str:
        return self._host_session.worker_generation_id

    def prior_effect_or_commit_uncertainty_recorded(self) -> bool:
        value = self._host_session.prior_effect_or_commit_uncertainty_recorded()
        if type(value) is not bool:
            raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
        return value

    def cancel(
        self,
        *,
        reason_code: str,
        expected_delegation_revision: int | None = None,
    ) -> SequentialCancellationResult:
        """Reserve first, then begin cancellation on this caller's SQLite connection."""

        if reason_code not in _CANCELLATION_REASONS or (
            expected_delegation_revision is not None
            and (type(expected_delegation_revision) is not int or expected_delegation_revision < 1)
        ):
            raise ValueError("sequential cancellation reason is invalid.")
        with self._lock:
            if self._used:
                raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
            self._used = True

        reservation = self._host_session.reserve_cancellation_attempt()
        if reservation is None:
            self._release_after_no_effect()
            return _unavailable_result()

        result: SequentialCancellationResult
        begin_dispatched = False
        try:
            with closing(connect_existing_database(database_path(self._app_home))) as connection:
                latest = SQLiteSequentialRunDelegationStore(connection).get(
                    self._delegation.delegation_id
                )
                if (
                    type(latest) is not SequentialRunDelegation
                    or latest.scope != self._delegation.scope
                    or latest.delegation_scope_digest != self._delegation.delegation_scope_digest
                ):
                    raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE)
                from branespace.app.services.agents.runs.function_tools.execution.currentness import (
                    FunctionToolRunCurrentness,
                )

                inspection = (
                    self._currentness._for_live_cancellation(
                        connection, host=self._host_session, reservation=reservation
                    )
                    if type(self._currentness) is FunctionToolRunCurrentness
                    else self._currentness
                )
                cancellation = _compose_sequential_agent_run_cancellation(
                    connection=connection,
                    currentness=inspection,
                )
                timestamp = _now()
                begin_dispatched = True
                result = cancellation.begin_cancellation(
                    job_id=self._delegation.scope.job_id,
                    run_id=self._delegation.scope.run_id,
                    delegation_id=self._delegation.delegation_id,
                    expected_delegation_revision=(
                        latest.revision
                        if expected_delegation_revision is None
                        else expected_delegation_revision
                    ),
                    owner=self._host_session,
                    reason_code=reason_code,
                    revoked_at=timestamp,
                    closed_at=timestamp,
                )
                if type(result) is not SequentialCancellationResult:
                    result = _outcome_unknown_result()
        except Exception:
            result = _outcome_unknown_result() if begin_dispatched else _unavailable_result()

        try:
            self._host_session.publish_cancellation_result(reservation, result)
        except Exception:
            raise SequentialAgentLiveCancellationUnavailable(_CONTROL_UNAVAILABLE) from None
        if result.state in _NO_EFFECT_RESULT_STATES:
            self._release_after_no_effect()
        return result

    def _release_after_no_effect(self) -> None:
        with self._lock:
            self._used = False

    def __repr__(self) -> str:
        return "<sequential agent live cancellation control>"

    def __copy__(self) -> NoReturn:
        raise TypeError("live cancellation control is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("live cancellation control is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("live cancellation control is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("live cancellation control is nonserializable.")


def _mint_sequential_agent_live_cancellation_control(
    *,
    app_home: Path,
    host_session: SequentialAgentWorkerHostSession,
    currentness: SequentialAgentExecutionCurrentnessCustody,
    delegation: SequentialRunDelegation,
) -> _SequentialAgentRunLiveCancellationControl:
    return _SequentialAgentRunLiveCancellationControl(
        app_home=app_home,
        host_session=host_session,
        currentness=currentness,
        delegation=delegation,
        _guard=_CONTROL_GUARD,
    )


def _create_sequential_agent_live_cancellation_control_slot() -> (
    _SequentialAgentLiveCancellationControlSlot
):
    return _SequentialAgentLiveCancellationControlSlot(_guard=_SLOT_GUARD)


def _compose_sequential_agent_run_cancellation(
    *,
    connection: Any,
    currentness: SequentialAgentExecutionCurrentnessCustody | FunctionToolRunCurrentness,
) -> SequentialAgentRunCancellationCoordinator:
    """Compose all cancellation writers on one caller-thread SQLite connection."""

    from branespace.app.services.agents.runs.function_tools.execution.currentness import (
        FunctionToolRunCurrentness,
        _FunctionToolLiveCancellationCurrentness,
    )

    if type(currentness) not in {
        SequentialAgentExecutionCurrentnessCustody,
        FunctionToolRunCurrentness,
        _FunctionToolLiveCancellationCurrentness,
    }:
        raise TypeError("sequential cancellation composition is invalid.")
    function_tools = type(currentness) in {
        FunctionToolRunCurrentness,
        _FunctionToolLiveCancellationCurrentness,
    }
    if function_tools and connection is not currentness._connection:
        raise TypeError("function-tool cancellation requires its exact owner connection.")
    runtime_store = SQLiteRuntimeStore(connection)
    events = SQLiteEventStore(connection)
    relations = SQLiteRelationStore(connection)
    transactions = currentness._transactions if function_tools else SQLiteUnitOfWork(connection)
    delegations = SQLiteSequentialRunDelegationStore(
        connection,
        transactions=transactions,
    )
    approvals = SQLiteSequentialComputerOperationApprovalStore(
        connection,
        transactions=transactions,
    )
    runtime = RuntimeService(
        runtime=runtime_store,
        events=events,
        transactions=transactions,
    )
    terminalizer = (
        None
        if type(currentness) is _FunctionToolLiveCancellationCurrentness
        else SequentialAgentRunTerminalizer(
            runtime_store=runtime_store,
            runtime=runtime,
            events=events,
            delegations=delegations,
            transactions=transactions,
            fence=SequentialAgentRunTerminalIntegrityFence(
                transactions=transactions,
                events=events,
                relations=relations,
                computer_operations=SQLiteSequentialRunComputerExecutionStore(connection),
                computer_approvals=approvals,
                currentness=currentness,
            ),
        )
    )
    return SequentialAgentRunCancellationCoordinator(
        runtime_store=runtime_store,
        delegations=delegations,
        transactions=transactions,
        fence=SequentialAgentRunCancellationIntegrityFence(
            transactions=transactions,
            currentness=currentness,
            approvals=approvals,
        ),
        terminalizer=terminalizer,
    )


def _unavailable_result() -> SequentialCancellationResult:
    return SequentialCancellationResult(
        state="unavailable",
        reason_code=SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON,
    )


def _outcome_unknown_result() -> SequentialCancellationResult:
    return SequentialCancellationResult(
        state="outcome_unknown",
        reason_code=SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
    )


def _require_wait_timeout(value: object) -> float:
    if (
        type(value) not in {int, float}
        or not math.isfinite(value)
        or value < 0
        or value > _CONTROL_WAIT_MAX_SECONDS
    ):
        raise ValueError("live cancellation wait must be between zero and two seconds.")
    return float(value)


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


__all__: tuple[str, ...] = ()
