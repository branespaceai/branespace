"""Dedicated owner-thread lane for one ADR-123 HTTP challenge."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from queue import Empty, Queue
from threading import Event, Lock, Thread
from typing import Any, Protocol

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SequentialHttpCancellationCommand,
    SequentialHttpCancellationDurablePreflightState,
    SequentialHttpChallengeAbandonReason,
    SequentialHttpChallengeCancellationDisposition,
    SequentialHttpChallengeCancellationError,
    SequentialHttpChallengeLaneState,
    SequentialHttpChallengeOwnershipDisposition,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpChallengePreparationResult,
    SequentialHttpChallengeStartDisposition,
    SequentialHttpChallengeStartError,
    SequentialHttpInitialApprovalCommand,
    SequentialHttpInitialApprovalOutcome,
    SequentialHttpLiveRunControl,
    SequentialHttpOperationApprovalDecisionCommand,
    SequentialHttpOperationApprovalDecisionResult,
    SequentialHttpOperationApprovalDecisionState,
    SequentialHttpOperationApprovalQueryResult,
    SequentialHttpOperationApprovalQueryState,
    SequentialHttpStartCommand,
    revalidate_challenge_preparation,
    revalidate_command_result,
    timestamp,
    utc_snapshot,
)
from branespace.app.services.agent_runs.sequential.http_challenge_idempotency_gates import (
    SequentialHttpCancellationPreflight,
    SequentialHttpStartPreflight,
    _new_cancellation_preflight,
    _new_start_preflight,
)
from branespace.app.services.agent_runs.sequential.http_challenge_live_control import (
    SequentialHttpLiveControlPublication,
    _SequentialHttpLiveControlSlot,
)
from branespace.app.services.agent_runs.sequential.http_command_idempotency import (
    SequentialHttpIdempotencyReservationEvidence,
)
from branespace.app.services.agent_runs.sequential.http_live_inspection import (
    SQLiteSequentialHttpLiveInspector,
)
from branespace.app.services.agent_runs.sequential.initial_challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.agent_runs.sequential.inspection import (
    SequentialAgentRunInspection,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunApprovalDecisionResult,
    SequentialRunPrepareRequest,
)

_MAX_PENDING_IDEMPOTENCY_PREFLIGHTS = 16


class SequentialHttpChallengeOwner(Protocol):
    """Thread-affine backend retaining all non-reconstructible private custody.

    Preparation and decisions must use their already-governing bounded storage,
    preflight, and challenge deadlines. ``start`` is synchronously unbounded by
    design because ADR-123 defines no Run deadline, but it must publish live
    control before waiting on a worker so bounded cancel/shutdown remains live.
    """

    def prepare(
        self,
        request: SequentialRunPrepareRequest,
    ) -> SequentialHttpChallengePreparationResult: ...

    def decide_initial_approval(
        self,
        command: SequentialHttpInitialApprovalCommand,
    ) -> SequentialHttpInitialApprovalOutcome: ...

    def classify_initial_approval(self) -> SequentialHttpInitialApprovalOutcome: ...

    def preflight_start(
        self,
        command: SequentialHttpStartCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpStartIdempotencyInput: ...

    def start(
        self,
        command: SequentialHttpStartCommand,
        *,
        live_control: SequentialHttpLiveControlPublication,
    ) -> AgentRunSequentialCommandResult: ...

    def abandon(self, reason: SequentialHttpChallengeAbandonReason) -> None: ...

    def close(self) -> None: ...


class SequentialHttpChallengeOwnerFactory(Protocol):
    """Thread-safe non-retaining factory invoked only on the lane thread.

    Production factories must not index or persist returned owners. The lane is
    their sole process-local custody root.
    """

    def create_owner(self) -> SequentialHttpChallengeOwner: ...


class _SequentialHttpChallengeManagerPort(Protocol):
    def _register_prepared(
        self,
        *,
        challenge_id: str,
        lane: _SequentialHttpChallengeLane,
    ) -> bool: ...

    def _register_live_control(
        self,
        *,
        challenge_id: str,
        job_id: str,
        lane: _SequentialHttpChallengeLane,
    ) -> None: ...

    def _lane_closed(
        self,
        *,
        challenge_id: str | None,
        job_id: str | None,
        lane: _SequentialHttpChallengeLane,
        settlement_failed: bool,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class _InitialApprovalEnvelope:
    command: SequentialHttpInitialApprovalCommand
    reply: _TypedReply[SequentialRunApprovalDecisionResult]


@dataclass(frozen=True, slots=True)
class _InitialApprovalClassificationEnvelope:
    reply: _TypedReply[SequentialRunApprovalDecisionResult]


@dataclass(frozen=True, slots=True)
class _StartEnvelope:
    preflight: SequentialHttpStartPreflight
    reply: _TypedReply[AgentRunSequentialCommandResult]


@dataclass(frozen=True, slots=True)
class _StartPreflightEnvelope:
    command: SequentialHttpStartCommand
    verified_authority_scope: str
    idempotency_key: str
    reply: _TypedReply[SequentialHttpStartPreflight]


@dataclass(frozen=True, slots=True)
class _AbandonEnvelope:
    reason: SequentialHttpChallengeAbandonReason


type _LaneCommand = (
    _InitialApprovalEnvelope
    | _InitialApprovalClassificationEnvelope
    | _StartPreflightEnvelope
    | _StartEnvelope
    | _AbandonEnvelope
)


class _SequentialHttpChallengeLane:
    __slots__ = (
        "_abandon_retry_seconds",
        "_challenge_id",
        "_cancellation_preflights",
        "_commands",
        "_factory",
        "_job_id",
        "_live_control",
        "_lock",
        "_manager",
        "_max_wake_seconds",
        "_preparation_reply",
        "_request",
        "_settlement_failed",
        "_settlement_max_attempts",
        "_shutdown_requested",
        "_start_reserved",
        "_start_idempotency_input",
        "_start_preflight_pending",
        "_start_preflights",
        "_state",
        "_thread",
        "_utc_now",
    )

    def __init__(
        self,
        *,
        manager: _SequentialHttpChallengeManagerPort,
        factory: SequentialHttpChallengeOwnerFactory,
        request: SequentialRunPrepareRequest,
        preparation_reply: _TypedReply[SequentialHttpChallengePreparationResult],
        utc_now: Any,
        max_wake_seconds: float,
        abandon_retry_seconds: float,
        settlement_max_attempts: int,
    ) -> None:
        self._manager = manager
        self._factory = factory
        self._request = request
        self._preparation_reply = preparation_reply
        self._utc_now = utc_now
        self._max_wake_seconds = max_wake_seconds
        self._abandon_retry_seconds = abandon_retry_seconds
        self._settlement_max_attempts = settlement_max_attempts
        self._commands: Queue[_LaneCommand] = Queue()
        self._lock = Lock()
        self._state = SequentialHttpChallengeLaneState.CREATING
        self._start_reserved = False
        self._start_preflights: set[SequentialHttpStartPreflight] = set()
        self._start_preflight_pending = 0
        self._cancellation_preflights: set[SequentialHttpCancellationPreflight] = set()
        self._start_idempotency_input: SequentialHttpStartIdempotencyInput | None = None
        self._shutdown_requested = False
        self._settlement_failed = False
        self._challenge_id: str | None = None
        self._job_id: str | None = None
        self._live_control = _SequentialHttpLiveControlSlot(self)
        self._thread = Thread(
            target=self._run,
            name="branespace-sequential-http-challenge-owner",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout_seconds: float) -> None:
        self._thread.join(timeout_seconds)

    def submit_initial_approval(
        self,
        command: SequentialHttpInitialApprovalCommand,
    ) -> _TypedReply[SequentialRunApprovalDecisionResult]:
        reply: _TypedReply[SequentialRunApprovalDecisionResult] = _TypedReply()
        with self._lock:
            self._require_prepared_command_locked()
            self._commands.put(_InitialApprovalEnvelope(command, reply))
        return reply

    def submit_start_preflight(
        self,
        command: SequentialHttpStartCommand,
        *,
        verified_authority_scope: str,
        idempotency_key: str,
    ) -> _TypedReply[SequentialHttpStartPreflight]:
        reply: _TypedReply[SequentialHttpStartPreflight] = _TypedReply()
        with self._lock:
            self._require_prepared_command_locked()
            if (
                self._start_preflight_pending + len(self._start_preflights)
                >= _MAX_PENDING_IDEMPOTENCY_PREFLIGHTS
            ):
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            self._start_preflight_pending += 1
            self._commands.put(
                _StartPreflightEnvelope(
                    command,
                    verified_authority_scope,
                    idempotency_key,
                    reply,
                )
            )
        return reply

    def submit_start(
        self,
        preflight: SequentialHttpStartPreflight,
        reservation: SequentialHttpIdempotencyReservationEvidence,
    ) -> _TypedReply[AgentRunSequentialCommandResult]:
        try:
            if type(preflight) is not SequentialHttpStartPreflight:
                raise TypeError(HTTP_OWNER_UNAVAILABLE)
            preflight._require_fresh_reservation(reservation)
        except Exception:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None
        reply: _TypedReply[AgentRunSequentialCommandResult] = _TypedReply()
        with self._lock:
            self._require_prepared_command_locked()
            if preflight not in self._start_preflights:
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            self._start_preflights.clear()
            self._start_reserved = True
            self._commands.put(_StartEnvelope(preflight, reply))
        return reply

    def submit_initial_approval_classification(
        self,
    ) -> _TypedReply[SequentialRunApprovalDecisionResult]:
        reply: _TypedReply[SequentialRunApprovalDecisionResult] = _TypedReply()
        with self._lock:
            self._require_prepared_command_locked()
            self._commands.put(_InitialApprovalClassificationEnvelope(reply))
        return reply

    def get_computer_operation_approval(
        self,
        *,
        presenter_session_id: str,
    ) -> SequentialHttpOperationApprovalQueryResult:
        self._require_claimed()
        control = self._live_control.current()
        if control is None:
            return SequentialHttpOperationApprovalQueryResult(
                state=SequentialHttpOperationApprovalQueryState.NONE
            )
        result = control.get_computer_operation_approval(presenter_session_id=presenter_session_id)
        if type(result) is not SequentialHttpOperationApprovalQueryResult:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        return result

    def inspect_live_run(
        self,
        *,
        inspector: SQLiteSequentialHttpLiveInspector,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialAgentRunInspection | None:
        self._require_claimed()
        return self._live_control.inspect_current_run(
            inspector=inspector,
            job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )

    def decide_computer_operation_approval(
        self,
        command: SequentialHttpOperationApprovalDecisionCommand,
    ) -> SequentialHttpOperationApprovalDecisionResult:
        self._require_claimed()
        control = self._live_control.current()
        if control is None:
            return SequentialHttpOperationApprovalDecisionResult(
                approval_id=command.approval_id,
                state=SequentialHttpOperationApprovalDecisionState.UNAVAILABLE,
            )
        result = control.decide_computer_operation_approval(command)
        if type(result) is not SequentialHttpOperationApprovalDecisionResult:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        return result

    def preflight_cancellation(
        self,
        command: SequentialHttpCancellationCommand,
        *,
        verified_authority_scope: str,
        idempotency_key: str,
        expected_idempotency_input: SequentialHttpCancelIdempotencyInput,
    ) -> SequentialHttpCancellationPreflight:
        self._require_claimed()
        control = self._live_control.current()
        if control is None:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        if (
            control.job_id != command.job_id
            or control.run_id != command.run_id
            or control.delegation_id != expected_idempotency_input.delegation_id
        ):
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        preflight = _new_cancellation_preflight(
            command=command,
            idempotency_input=control.preflight_cancellation(
                command,
                verified_authority_scope=verified_authority_scope,
            ),
            expected_idempotency_input=expected_idempotency_input,
            idempotency_key=idempotency_key,
            verified_authority_scope=verified_authority_scope,
            durable_state=SequentialHttpCancellationDurablePreflightState.LIVE_OWNER,
        )
        with self._lock:
            if (
                self._state is not SequentialHttpChallengeLaneState.CLAIMED
                or self._shutdown_requested
                or len(self._cancellation_preflights) >= _MAX_PENDING_IDEMPOTENCY_PREFLIGHTS
            ):
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            self._cancellation_preflights.add(preflight)
        return preflight

    def cancel(
        self,
        preflight: SequentialHttpCancellationPreflight,
        reservation: SequentialHttpIdempotencyReservationEvidence,
    ) -> AgentRunSequentialCommandResult:
        try:
            if type(preflight) is not SequentialHttpCancellationPreflight:
                raise TypeError(HTTP_OWNER_UNAVAILABLE)
            preflight._require_fresh_reservation(reservation)
            command = preflight._command_for_control()
            with self._lock:
                if (
                    self._state is not SequentialHttpChallengeLaneState.CLAIMED
                    or self._shutdown_requested
                    or preflight not in self._cancellation_preflights
                ):
                    raise ValueError(HTTP_OWNER_UNAVAILABLE)
                self._cancellation_preflights.clear()
        except BaseException:
            raise SequentialHttpChallengeCancellationError(
                SequentialHttpChallengeCancellationDisposition.CLASSIFY_DURABLE_STATE
            ) from None
        try:
            control = self._live_control.current()
            if (
                control is None
                or control.job_id != command.job_id
                or control.run_id != command.run_id
            ):
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
            return revalidate_command_result(
                control.cancel(command),
                namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
            )
        except BaseException:
            raise SequentialHttpChallengeCancellationError(
                SequentialHttpChallengeCancellationDisposition.OUTCOME_UNKNOWN
            ) from None

    def request_host_shutdown(self) -> None:
        with self._lock:
            if self._state is SequentialHttpChallengeLaneState.CLOSED:
                return
            if self._shutdown_requested:
                return
            self._shutdown_requested = True
            if not self._start_reserved:
                self._commands.put(
                    _AbandonEnvelope(SequentialHttpChallengeAbandonReason.HOST_SHUTDOWN)
                )

    def drive_host_shutdown_control(self) -> None:
        self._live_control.drive_host_shutdown()

    def _run(self) -> None:
        owner: SequentialHttpChallengeOwner | None = None
        try:
            owner = self._factory.create_owner()
            _require_owner(owner)
            preparation = revalidate_challenge_preparation(owner.prepare(self._request))
            if preparation.state is not SequentialRunInitialChallengePreparationState.PREPARED:
                self._abandon_and_close(
                    owner,
                    reason=SequentialHttpChallengeAbandonReason.PREPARATION_FAILED,
                )
                owner = None
                self._preparation_reply.set_result(preparation)
                return
            challenge_id = preparation.challenge_id
            expires_at = preparation.expires_at
            if challenge_id is None or expires_at is None:
                raise TypeError(HTTP_OWNER_UNAVAILABLE)
            self._challenge_id = challenge_id
            self._start_idempotency_input = _start_input_from_preparation(preparation)
            with self._lock:
                shutdown_requested = self._shutdown_requested
            if shutdown_requested or not self._manager._register_prepared(
                challenge_id=challenge_id,
                lane=self,
            ):
                self._abandon_and_close(
                    owner,
                    reason=SequentialHttpChallengeAbandonReason.HOST_SHUTDOWN,
                )
                owner = None
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            with self._lock:
                self._state = SequentialHttpChallengeLaneState.PREPARED
            if self._is_expired(expires_at):
                self._abandon_and_close(
                    owner,
                    reason=SequentialHttpChallengeAbandonReason.EXPIRED,
                )
                owner = None
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            self._preparation_reply.set_result(preparation)
            self._serve_prepared(owner, expires_at=expires_at)
            owner = None
        except BaseException:
            self._preparation_reply.set_exception(
                SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            )
            if owner is not None:
                self._abandon_and_close(
                    owner,
                    reason=SequentialHttpChallengeAbandonReason.PREPARATION_RESPONSE_UNAVAILABLE,
                )
        finally:
            self._live_control.close_from_owner_thread()
            with self._lock:
                self._state = SequentialHttpChallengeLaneState.CLOSED
                self._start_preflights.clear()
                self._cancellation_preflights.clear()
                self._start_idempotency_input = None
            self._drain_pending()
            with self._lock:
                self._start_preflight_pending = 0
            self._manager._lane_closed(
                challenge_id=self._challenge_id,
                job_id=self._job_id,
                lane=self,
                settlement_failed=self._settlement_failed,
            )

    def _serve_prepared(
        self,
        owner: SequentialHttpChallengeOwner,
        *,
        expires_at: str,
    ) -> None:
        while True:
            try:
                remaining = self._remaining_seconds(expires_at)
            except Exception:
                self._abandon_and_close(
                    owner,
                    reason=SequentialHttpChallengeAbandonReason.EXPIRED,
                )
                return
            if remaining <= 0.0:
                self._abandon_and_close(
                    owner,
                    reason=SequentialHttpChallengeAbandonReason.EXPIRED,
                )
                return
            try:
                command = self._commands.get(timeout=min(remaining, self._max_wake_seconds))
            except Empty:
                continue
            if type(command) is _AbandonEnvelope:
                self._abandon_and_close(owner, reason=command.reason)
                return
            try:
                expired = self._is_expired(expires_at)
            except Exception:
                expired = True
            if expired:
                self._reject_command(command)
                self._abandon_and_close(
                    owner,
                    reason=SequentialHttpChallengeAbandonReason.EXPIRED,
                )
                return
            if self._shutdown_was_requested():
                self._reject_command(command)
                self._abandon_and_close(
                    owner,
                    reason=SequentialHttpChallengeAbandonReason.HOST_SHUTDOWN,
                )
                return
            if type(command) is _InitialApprovalEnvelope:
                self._handle_initial_approval(owner, command)
                if self._lane_state() is SequentialHttpChallengeLaneState.CLOSED:
                    return
                continue
            if type(command) is _InitialApprovalClassificationEnvelope:
                self._handle_initial_approval_classification(owner, command)
                if self._lane_state() is SequentialHttpChallengeLaneState.CLOSED:
                    return
                continue
            if type(command) is _StartPreflightEnvelope:
                self._handle_start_preflight(owner, command)
                continue
            if type(command) is _StartEnvelope:
                self._handle_start(owner, command)
                return
            raise RuntimeError(HTTP_OWNER_UNAVAILABLE)

    def _handle_start_preflight(
        self,
        owner: SequentialHttpChallengeOwner,
        envelope: _StartPreflightEnvelope,
    ) -> None:
        pending_released = False
        try:
            expected = self._start_idempotency_input
            if expected is None:
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
            preflight = _new_start_preflight(
                command=envelope.command,
                idempotency_input=owner.preflight_start(
                    envelope.command,
                    verified_authority_scope=envelope.verified_authority_scope,
                ),
                expected_idempotency_input=expected,
                idempotency_key=envelope.idempotency_key,
                verified_authority_scope=envelope.verified_authority_scope,
            )
            with self._lock:
                self._require_prepared_command_locked()
                if self._start_preflight_pending < 1:
                    raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
                self._start_preflight_pending -= 1
                pending_released = True
                if len(self._start_preflights) >= _MAX_PENDING_IDEMPOTENCY_PREFLIGHTS:
                    raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
                self._start_preflights.add(preflight)
            envelope.reply.set_result(preflight)
        except BaseException:
            with self._lock:
                if not pending_released and self._start_preflight_pending > 0:
                    self._start_preflight_pending -= 1
            envelope.reply.set_exception(
                SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            )

    def _handle_initial_approval(
        self,
        owner: SequentialHttpChallengeOwner,
        envelope: _InitialApprovalEnvelope,
    ) -> None:
        try:
            self._apply_initial_approval_outcome(
                owner,
                outcome=owner.decide_initial_approval(envelope.command),
                reply=envelope.reply,
            )
        except BaseException:
            envelope.reply.set_exception(
                SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            )
            self._abandon_and_close(
                owner,
                reason=SequentialHttpChallengeAbandonReason.APPROVAL_TERMINAL,
            )

    def _handle_initial_approval_classification(
        self,
        owner: SequentialHttpChallengeOwner,
        envelope: _InitialApprovalClassificationEnvelope,
    ) -> None:
        try:
            self._apply_initial_approval_outcome(
                owner,
                outcome=owner.classify_initial_approval(),
                reply=envelope.reply,
            )
        except BaseException:
            envelope.reply.set_exception(
                SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            )
            self._abandon_and_close(
                owner,
                reason=SequentialHttpChallengeAbandonReason.APPROVAL_TERMINAL,
            )

    def _apply_initial_approval_outcome(
        self,
        owner: SequentialHttpChallengeOwner,
        *,
        outcome: SequentialHttpInitialApprovalOutcome,
        reply: _TypedReply[SequentialRunApprovalDecisionResult],
    ) -> None:
        if type(outcome) is not SequentialHttpInitialApprovalOutcome:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        if outcome.result.payload["challenge_id"] != self._challenge_id:
            raise ValueError(HTTP_OWNER_UNAVAILABLE)
        if outcome.ownership_disposition is SequentialHttpChallengeOwnershipDisposition.ABANDON:
            settled = self._abandon_and_close(
                owner,
                reason=SequentialHttpChallengeAbandonReason.APPROVAL_TERMINAL,
            )
            if not settled:
                reply.set_exception(
                    SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
                )
                return
        reply.set_result(outcome.result)

    def _handle_start(
        self,
        owner: SequentialHttpChallengeOwner,
        envelope: _StartEnvelope,
    ) -> None:
        command = envelope.preflight._command_for_owner()
        if command.challenge_packet.challenge_id != self._challenge_id:
            envelope.reply.set_exception(
                SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            )
            self._abandon_and_close(
                owner,
                reason=SequentialHttpChallengeAbandonReason.START_OUTCOME_UNKNOWN,
            )
            return
        with self._lock:
            self._state = SequentialHttpChallengeLaneState.CLAIMED
        try:
            result = revalidate_command_result(
                owner.start(
                    command,
                    live_control=SequentialHttpLiveControlPublication(self._live_control),
                ),
                namespace=AgentRunSequentialCommandNamespace.START,
            )
            if not self._close_owner(owner):
                raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
            envelope.reply.set_result(result)
        except SequentialHttpChallengeStartError as exc:
            if (
                type(exc) is SequentialHttpChallengeStartError
                and type(exc.disposition) is SequentialHttpChallengeStartDisposition
            ):
                error: BaseException = SequentialHttpChallengeStartError(exc.disposition)
            else:
                error = SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            envelope.reply.set_exception(error)
            self._abandon_and_close(
                owner,
                reason=SequentialHttpChallengeAbandonReason.START_OUTCOME_UNKNOWN,
            )
        except BaseException:
            envelope.reply.set_exception(
                SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            )
            self._abandon_and_close(
                owner,
                reason=SequentialHttpChallengeAbandonReason.START_OUTCOME_UNKNOWN,
            )

    def _abandon_and_close(
        self,
        owner: SequentialHttpChallengeOwner,
        *,
        reason: SequentialHttpChallengeAbandonReason,
    ) -> bool:
        with self._lock:
            self._state = SequentialHttpChallengeLaneState.ABANDONING
        abandoned = self._bounded_owner_call(lambda: owner.abandon(reason))
        closed = self._close_owner(owner)
        settled = abandoned and closed
        if not settled:
            self._settlement_failed = True
        return settled

    def _close_owner(self, owner: SequentialHttpChallengeOwner) -> bool:
        closed = self._bounded_owner_call(owner.close)
        with self._lock:
            self._state = SequentialHttpChallengeLaneState.CLOSED
        return closed

    def _bounded_owner_call(self, action: Callable[[], None]) -> bool:
        for attempt in range(self._settlement_max_attempts):
            try:
                action()
                return True
            except BaseException:
                if attempt + 1 < self._settlement_max_attempts:
                    Event().wait(self._abandon_retry_seconds)
        return False

    def _remaining_seconds(self, expires_at: str) -> float:
        return max(
            0.0,
            (timestamp("expires_at", expires_at) - utc_snapshot(self._utc_now)).total_seconds(),
        )

    def _is_expired(self, expires_at: str) -> bool:
        return self._remaining_seconds(expires_at) <= 0.0

    def _require_prepared_command_locked(self) -> None:
        if (
            self._state is not SequentialHttpChallengeLaneState.PREPARED
            or self._start_reserved
            or self._shutdown_requested
        ):
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)

    def _require_claimed(self) -> None:
        with self._lock:
            if self._state is not SequentialHttpChallengeLaneState.CLAIMED:
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)

    def _shutdown_was_requested(self) -> bool:
        with self._lock:
            return self._shutdown_requested

    def _lane_state(self) -> SequentialHttpChallengeLaneState:
        with self._lock:
            return self._state

    def _live_control_published(
        self,
        control: SequentialHttpLiveRunControl,
    ) -> None:
        if control.challenge_id != self._challenge_id:
            raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
        self._job_id = control.job_id
        self._manager._register_live_control(
            challenge_id=control.challenge_id,
            job_id=control.job_id,
            lane=self,
        )

    def _reject_command(self, command: _LaneCommand) -> None:
        if type(command) in {
            _InitialApprovalEnvelope,
            _InitialApprovalClassificationEnvelope,
            _StartPreflightEnvelope,
            _StartEnvelope,
        }:
            if type(command) is _StartPreflightEnvelope:
                with self._lock:
                    if self._start_preflight_pending > 0:
                        self._start_preflight_pending -= 1
            command.reply.set_exception(
                SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            )

    def _drain_pending(self) -> None:
        while True:
            try:
                pending = self._commands.get_nowait()
            except Empty:
                return
            self._reject_command(pending)


class _TypedReply[T]:
    __slots__ = ("_error", "_event", "_lock", "_ready", "_taken", "_value")

    def __init__(self) -> None:
        self._lock = Lock()
        self._event = Event()
        self._ready = False
        self._taken = False
        self._value: T | None = None
        self._error: BaseException | None = None

    def set_result(self, value: T) -> None:
        with self._lock:
            if self._ready or self._taken:
                return
            self._ready = True
            self._value = value
            self._event.set()

    def set_exception(self, error: BaseException) -> None:
        with self._lock:
            if self._ready or self._taken:
                return
            self._ready = True
            self._error = error
            self._event.set()

    def take(
        self,
        *,
        abort_event: Event,
        max_wake_seconds: float,
    ) -> T:
        if type(abort_event) is not Event or max_wake_seconds <= 0.0:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        while not self._event.wait(max_wake_seconds):
            if abort_event.is_set():
                with self._lock:
                    if not self._ready:
                        self._taken = True
                        raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        with self._lock:
            if self._taken:
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            self._taken = True
            error = self._error
            value = self._value
            self._error = None
            self._value = None
        if error is not None:
            raise error
        if value is None:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        return value


def _start_input_from_preparation(
    preparation: SequentialHttpChallengePreparationResult,
) -> SequentialHttpStartIdempotencyInput:
    result = preparation.prepare_result
    if result is None:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    plan = result.plan.payload
    return SequentialHttpStartIdempotencyInput(
        {
            "command_origin": "local.http",
            "authority_scope": plan["authority_scope"],
            "challenge_id": plan["challenge_id"],
            "invocation_id": plan["invocation_id"],
            "execution_profile": plan["execution_profile"],
            "binding_digest": plan["agent_binding_digest"],
            "plan_commitment": result.plan_commitment,
        }
    )


def _require_owner(value: object) -> None:
    for name in (
        "prepare",
        "decide_initial_approval",
        "classify_initial_approval",
        "preflight_start",
        "start",
        "abandon",
        "close",
    ):
        if not callable(getattr(value, name, None)):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)


__all__ = (
    "SequentialHttpChallengeOwner",
    "SequentialHttpChallengeOwnerFactory",
)
