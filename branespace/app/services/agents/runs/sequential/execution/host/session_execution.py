"""Guarded live execution ownership and cancellation handoff for one host session."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from threading import Condition, Lock, get_ident
from typing import NoReturn

from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerBootstrapSession,
    _require_agent_run_sequential_worker_termination_evidence,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
    SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON,
    SequentialCancellationResult,
    SequentialCancellationRevocationCustody,
)

from .session_contracts import (
    SequentialAgentWorkerHostSessionUnavailable,
    _require_uuid,
)

_HANDOFF_WAIT_MAX_SECONDS = 2.0
_TERMINATION_WAIT_SECONDS = 5.0
_CANCELLATION_REASONS = frozenset(
    {"operator_cancelled", "outer_authority_revoked", "host_shutdown"}
)
_NO_CUSTODY_RESULT_REASONS = {
    "already_terminal": frozenset({"already_terminal"}),
    "cancellation_in_progress": frozenset({"cancellation_in_progress"}),
    "outcome_unknown": frozenset({SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON}),
    "revision_conflict": frozenset({"delegation_revision_changed"}),
    "unavailable": frozenset(
        {
            SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON,
            "delegation_revision_invalid",
            "structural_invalid",
            "terminal_reason_invalid",
        }
    ),
}
_NO_EFFECT_RESULT_STATES = frozenset(
    {"already_terminal", "cancellation_in_progress", "revision_conflict", "unavailable"}
)
_RESERVATION_SEAL = object()
_CONTINUATION_SEAL = object()
_UNAVAILABLE_MESSAGE = "sequential agent worker-host execution is unavailable."


@dataclass(frozen=True, slots=True, repr=False, init=False)
class SequentialAgentCancellationAttemptReservation:
    """One-use permission to begin cancellation before the owner's close barrier."""

    run_id: str
    session_id: str
    worker_generation_id: str
    _publisher_thread_id: int = field(repr=False, compare=False)

    def __init__(
        self,
        *,
        run_id: str,
        session_id: str,
        worker_generation_id: str,
        publisher_thread_id: int,
        _seal: object,
    ) -> None:
        if _seal is not _RESERVATION_SEAL:
            raise TypeError("cancellation reservation requires live host custody.")
        if type(publisher_thread_id) is not int or publisher_thread_id != get_ident():
            raise TypeError("cancellation reservation publisher is invalid.")
        object.__setattr__(self, "run_id", _require_uuid("run_id", run_id))
        object.__setattr__(self, "session_id", _require_uuid("session_id", session_id))
        object.__setattr__(
            self,
            "worker_generation_id",
            _require_uuid("worker_generation_id", worker_generation_id),
        )
        object.__setattr__(self, "_publisher_thread_id", publisher_thread_id)

    def __repr__(self) -> str:
        return "<sequential agent cancellation attempt reservation>"

    def __copy__(self) -> NoReturn:
        raise TypeError("cancellation reservation is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("cancellation reservation is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("cancellation reservation is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("cancellation reservation is nonserializable.")


@dataclass(frozen=True, slots=True, repr=False, init=False)
class SequentialAgentCancellationContinuation:
    """One-use, result-bearing handoff claimed only by the execution owner."""

    run_id: str
    session_id: str
    worker_generation_id: str
    result: SequentialCancellationResult = field(repr=False, compare=False)
    custody: SequentialCancellationRevocationCustody | None = field(
        repr=False,
        compare=False,
    )

    def __init__(
        self,
        *,
        run_id: str,
        session_id: str,
        worker_generation_id: str,
        result: SequentialCancellationResult,
        custody: SequentialCancellationRevocationCustody | None,
        _seal: object,
    ) -> None:
        if _seal is not _CONTINUATION_SEAL:
            raise TypeError("cancellation continuation requires live host custody.")
        if (
            type(result) is not SequentialCancellationResult
            or (
                custody is not None and type(custody) is not SequentialCancellationRevocationCustody
            )
            or result.revocation_custody is not custody
        ):
            raise TypeError("cancellation continuation is invalid.")
        object.__setattr__(self, "run_id", _require_uuid("run_id", run_id))
        object.__setattr__(self, "session_id", _require_uuid("session_id", session_id))
        object.__setattr__(
            self,
            "worker_generation_id",
            _require_uuid("worker_generation_id", worker_generation_id),
        )
        object.__setattr__(self, "result", result)
        object.__setattr__(self, "custody", custody)

    def __repr__(self) -> str:
        return "<sequential agent cancellation continuation>"

    def __copy__(self) -> NoReturn:
        raise TypeError("cancellation continuation is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("cancellation continuation is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("cancellation continuation is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("cancellation continuation is nonserializable.")


class _ExecutionCoordinationState:
    __slots__ = (
        "active_reservation",
        "attempt_admission_closed",
        "condition",
        "coordination_failed",
        "execution_phase",
        "handoff_claimed",
        "handoff_closed",
        "handoff_result",
        "job_id",
        "owner_thread_id",
        "request_seen",
        "run_id",
        "session_id",
        "termination_evidence",
        "termination_failed",
        "termination_in_progress",
        "worker_generation_id",
        "worker_session",
    )

    def __init__(
        self,
        *,
        job_id: str,
        run_id: str,
        session_id: str,
        worker_generation_id: str,
        owner_thread_id: int,
        worker_session: AgentRunSequentialWorkerBootstrapSession,
    ) -> None:
        if (
            type(worker_session) is not AgentRunSequentialWorkerBootstrapSession
            or type(owner_thread_id) is not int
            or owner_thread_id != get_ident()
        ):
            raise TypeError("worker execution binding is invalid.")
        try:
            actual_generation = worker_session.worker_generation_id
        except Exception:
            raise TypeError("worker execution binding is invalid.") from None
        if actual_generation != worker_generation_id:
            raise TypeError("worker execution binding is invalid.")
        self.job_id = _require_uuid("job_id", job_id)
        self.run_id = _require_uuid("run_id", run_id)
        self.session_id = _require_uuid("session_id", session_id)
        self.worker_generation_id = _require_uuid(
            "worker_generation_id",
            worker_generation_id,
        )
        self.owner_thread_id = owner_thread_id
        self.worker_session = worker_session
        self.condition = Condition(Lock())
        self.execution_phase = "ready"
        self.attempt_admission_closed = False
        self.active_reservation: SequentialAgentCancellationAttemptReservation | None = None
        self.request_seen = False
        self.termination_in_progress = False
        self.termination_failed = False
        self.termination_evidence: object | None = None
        self.handoff_result: SequentialCancellationResult | None = None
        self.handoff_claimed = False
        self.handoff_closed = False
        self.coordination_failed = False

    def require_owner_thread(self) -> None:
        if get_ident() != self.owner_thread_id:
            raise _unavailable()


class _SequentialHostExecutionCoordination:
    """Inherited host API; no execution or provider effect runs under its Condition."""

    __slots__ = ("_execution_coordination",)
    _cancellation_handoff_max_seconds = _HANDOFF_WAIT_MAX_SECONDS

    def _bind_worker_execution(
        self,
        *,
        job_id: str,
        run_id: str,
        session_id: str,
        worker_generation_id: str,
        owner_thread_id: int,
        worker_session: AgentRunSequentialWorkerBootstrapSession,
    ) -> None:
        try:
            object.__getattribute__(self, "_execution_coordination")
        except AttributeError:
            pass
        else:
            raise TypeError("worker execution binding is already initialized.")
        object.__setattr__(
            self,
            "_execution_coordination",
            _ExecutionCoordinationState(
                job_id=job_id,
                run_id=run_id,
                session_id=session_id,
                worker_generation_id=worker_generation_id,
                owner_thread_id=owner_thread_id,
                worker_session=worker_session,
            ),
        )

    @property
    def worker_session(self) -> AgentRunSequentialWorkerBootstrapSession:
        return self._execution_state().worker_session

    def mark_worker_execution_started(self) -> None:
        state = self._execution_state()
        state.require_owner_thread()
        with state.condition:
            if state.execution_phase != "ready":
                raise _unavailable()
            state.execution_phase = "executing"

    def reserve_cancellation_attempt(
        self,
    ) -> SequentialAgentCancellationAttemptReservation | None:
        """Reserve the only cancellation attempt before its database transaction."""

        state = self._execution_state()
        with state.condition:
            if (
                state.execution_phase != "executing"
                or state.attempt_admission_closed
            ):
                return None
            return _reserve_cancellation_attempt(state)

    def _reserve_terminal_cancellation_attempt(self):
        """Continue this owner's durable cancellation after external admission closes."""
        state = self._execution_state()
        state.require_owner_thread()
        with state.condition:
            if state.execution_phase != "returned" or not state.attempt_admission_closed:
                raise _unavailable()
            return _reserve_cancellation_attempt(state)

    def mark_worker_execution_returned(self) -> None:
        """Close cancellation admission at the worker-return linearization point."""

        state = self._execution_state()
        state.require_owner_thread()
        with state.condition:
            if state.execution_phase != "executing":
                raise _unavailable()
            state.execution_phase = "returned"
            state.attempt_admission_closed = True
            state.condition.notify_all()

    def cancellation_requested(self) -> bool:
        state = self._execution_state()
        with state.condition:
            return state.request_seen

    def terminate_and_reap_worker(self, *, reason_code: str) -> object:
        """Signal/reap the exact child once for the reserved CAS winner."""

        if reason_code not in _CANCELLATION_REASONS:
            raise _unavailable()
        state = self._execution_state()
        with state.condition:
            reservation = state.active_reservation
            if (
                type(reservation) is not SequentialAgentCancellationAttemptReservation
                or reservation._publisher_thread_id != get_ident()
                or state.execution_phase not in {"executing", "returned"}
                or state.handoff_closed
            ):
                raise _unavailable()
            if state.termination_evidence is not None:
                return state.termination_evidence
            if state.termination_failed:
                raise _unavailable()
            if state.termination_in_progress:
                deadline = time.monotonic() + _TERMINATION_WAIT_SECONDS
                while state.termination_in_progress:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise _unavailable()
                    state.condition.wait(timeout=remaining)
                if state.termination_evidence is not None:
                    return state.termination_evidence
                raise _unavailable()
            state.termination_in_progress = True
            state.condition.notify_all()

        failed = False
        try:
            state.worker_session.terminate()
            evidence = state.worker_session.termination_evidence
            exact = _require_agent_run_sequential_worker_termination_evidence(
                state.worker_session,
                evidence,
            )
            if (
                exact.run_id != state.run_id
                or exact.session_id != state.session_id
                or exact.worker_generation_id != state.worker_generation_id
            ):
                raise _unavailable()
        except Exception:
            failed = True
            exact = None

        with state.condition:
            state.termination_in_progress = False
            state.termination_failed = failed
            state.termination_evidence = exact
            state.condition.notify_all()
        if failed or exact is None:
            raise _unavailable()
        return exact

    def publish_cancellation_result(
        self,
        reservation: SequentialAgentCancellationAttemptReservation,
        result: SequentialCancellationResult,
        /,
    ) -> None:
        """Settle a reservation; release no-effect or publish an owner handoff."""

        state = self._execution_state()
        with state.condition:
            if (
                type(reservation) is not SequentialAgentCancellationAttemptReservation
                or state.active_reservation is not reservation
                or reservation._publisher_thread_id != get_ident()
                or state.execution_phase not in {"executing", "returned"}
                or state.handoff_closed
                or state.handoff_claimed
                or state.handoff_result is not None
                or state.termination_in_progress
            ):
                raise _unavailable()
            _validate_cancellation_result(
                host_session=self,
                state=state,
                result=result,
            )
            state.active_reservation = None
            if result.state in _NO_EFFECT_RESULT_STATES:
                state.request_seen = False
                state.condition.notify_all()
                return
            state.handoff_result = result
            state.condition.notify_all()

    def claim_cancellation_continuation(
        self,
        *,
        timeout_seconds: float = _HANDOFF_WAIT_MAX_SECONDS,
    ) -> SequentialAgentCancellationContinuation | None:
        """Boundedly claim an exact result on the execution-owner thread."""

        state = self._execution_state()
        state.require_owner_thread()
        timeout = _require_wait_timeout(
            timeout_seconds, maximum=self._cancellation_handoff_max_seconds
        )
        with state.condition:
            if state.execution_phase != "returned" or state.handoff_claimed or state.handoff_closed:
                raise _unavailable()
            if not state.request_seen:
                return None
            deadline = time.monotonic() + timeout
            while state.handoff_result is None and state.active_reservation is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                state.condition.wait(timeout=remaining)
            result = state.handoff_result
            if result is None and state.active_reservation is None and not state.request_seen:
                return None
            if result is None:
                state.active_reservation = None
                state.handoff_closed = True
                state.coordination_failed = True
                state.condition.notify_all()
                raise _unavailable()
            state.handoff_result = None
            state.handoff_claimed = True
            state.handoff_closed = True
            state.condition.notify_all()
        return SequentialAgentCancellationContinuation(
            run_id=state.run_id,
            session_id=state.session_id,
            worker_generation_id=state.worker_generation_id,
            result=result,
            custody=result.revocation_custody,
            _seal=_CONTINUATION_SEAL,
        )

    def finish_execution_ownership(self) -> None:
        state = self._execution_state()
        state.require_owner_thread()
        with state.condition:
            unresolved_handoff = (
                state.active_reservation is not None
                or state.handoff_result is not None
                or state.termination_in_progress
                or state.coordination_failed
                or (state.request_seen and not state.handoff_claimed)
            )
            if (
                state.execution_phase != "returned"
                or not state.attempt_admission_closed
                or unresolved_handoff
            ):
                raise _unavailable()
            state.execution_phase = "finished"
            state.handoff_closed = True
            state.condition.notify_all()

    def finish_execution_ownership_after_failed_handoff(self) -> None:
        """Release failed handoff custody; the caller retains its own outcome evidence."""

        state = self._execution_state()
        state.require_owner_thread()
        with state.condition:
            if (
                state.execution_phase != "returned"
                or not state.attempt_admission_closed
                or not state.coordination_failed
                or state.active_reservation is not None
                or state.handoff_result is not None
                or state.termination_in_progress
            ):
                raise _unavailable()
            state.execution_phase = "finished"
            state.handoff_closed = True
            state.condition.notify_all()

    def _execution_state(self) -> _ExecutionCoordinationState:
        try:
            state = object.__getattribute__(self, "_execution_coordination")
        except Exception:
            raise _unavailable() from None
        if type(state) is not _ExecutionCoordinationState:
            raise _unavailable()
        return state


def _reserve_cancellation_attempt(state):
    if state.active_reservation is not None or state.request_seen or state.handoff_closed:
        return None
    reservation = SequentialAgentCancellationAttemptReservation(
        run_id=state.run_id, session_id=state.session_id,
        worker_generation_id=state.worker_generation_id,
        publisher_thread_id=get_ident(), _seal=_RESERVATION_SEAL,
    )
    state.active_reservation = reservation
    state.request_seen = True
    state.condition.notify_all()
    return reservation


def _validate_cancellation_result(
    *,
    host_session: object,
    state: _ExecutionCoordinationState,
    result: SequentialCancellationResult,
) -> None:
    if type(result) is not SequentialCancellationResult or result.terminalization is not None:
        raise _unavailable()
    custody = result.revocation_custody
    if custody is None:
        reasons = _NO_CUSTODY_RESULT_REASONS.get(result.state)
        revision = result.delegation_revision
        if (
            reasons is None
            or result.reason_code not in reasons
            or (
                result.state
                in {"already_terminal", "cancellation_in_progress", "revision_conflict"}
                and (type(revision) is not int or revision < 1)
            )
            or (
                result.state == "outcome_unknown"
                and revision is not None
                and (type(revision) is not int or revision < 1)
            )
            or (result.state == "unavailable" and revision is not None)
        ):
            raise _unavailable()
        return
    if (
        result.state != "revoked"
        or result.reason_code not in _CANCELLATION_REASONS
        or type(result.delegation_revision) is not int
        or result.delegation_revision < 1
        or type(custody) is not SequentialCancellationRevocationCustody
        or state.termination_failed
    ):
        raise _unavailable()
    parts = custody._peek()
    if parts is None or len(parts) != 9:
        raise _unavailable()
    (
        job_id,
        run_id,
        _delegation_id,
        revision,
        owner,
        worker_session,
        runtime_evidence,
        reason_code,
        _closed_at,
    ) = parts
    try:
        exact = _require_agent_run_sequential_worker_termination_evidence(
            state.worker_session,
            runtime_evidence,
        )
    except Exception:
        raise _unavailable() from None
    if (
        job_id != state.job_id
        or run_id != state.run_id
        or revision != result.delegation_revision
        or owner is not host_session
        or worker_session is not state.worker_session
        or runtime_evidence is not state.termination_evidence
        or exact is not runtime_evidence
        or exact.run_id != state.run_id
        or exact.session_id != state.session_id
        or exact.worker_generation_id != state.worker_generation_id
        or reason_code != result.reason_code
    ):
        raise _unavailable()


def _require_wait_timeout(value: object, *, maximum: float = _HANDOFF_WAIT_MAX_SECONDS) -> float:
    if type(value) not in {int, float} or not math.isfinite(value) or value < 0 or value > maximum:
        raise ValueError("cancellation handoff wait is outside the host's bound.")
    return float(value)


def _unavailable() -> SequentialAgentWorkerHostSessionUnavailable:
    return SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE_MESSAGE)


__all__: tuple[str, ...] = ()
