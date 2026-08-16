"""Private contracts and reply envelopes for one sequential HTTP lane."""

from __future__ import annotations

from dataclasses import dataclass
from threading import Event, Lock
from typing import TYPE_CHECKING, Protocol

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SequentialHttpChallengeAbandonReason,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpChallengePreparationResult,
    SequentialHttpInitialApprovalCommand,
    SequentialHttpInitialApprovalOutcome,
    SequentialHttpResponseConstructionChallengePreparationResult,
    SequentialHttpResponseConstructionInitialApprovalCommand,
    SequentialHttpResponseConstructionStartCommand,
    SequentialHttpStartCommand,
)
from branespace.app.services.agent_runs.sequential.http_challenge_idempotency_gates import (
    SequentialHttpResponseConstructionStartPreflight,
    SequentialHttpStartPreflight,
)
from branespace.app.services.agent_runs.sequential.http_challenge_live_control import (
    SequentialHttpLiveControlPublication,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_release_custody import (
    _SequentialHttpResponseConstructionStartReleaseCustody,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_transport_destination import (
    _SequentialHttpResponseConstructionLaneProducer,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandResult,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareRequest,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunApprovalDecisionResult,
    SequentialRunPrepareRequest,
)

if TYPE_CHECKING:
    from branespace.app.services.agent_runs.sequential.http_challenge_lane import (
        _SequentialHttpChallengeLane,
    )


class SequentialHttpChallengeOwner(Protocol):
    """Thread-affine backend retaining all non-reconstructible private custody."""

    def prepare(
        self,
        request: SequentialRunPrepareRequest,
    ) -> SequentialHttpChallengePreparationResult: ...

    def prepare_response_construction(
        self,
        request: SequentialRunResponseConstructionPrepareRequest,
    ) -> SequentialHttpResponseConstructionChallengePreparationResult: ...

    def decide_initial_approval(
        self,
        command: SequentialHttpInitialApprovalCommand,
    ) -> SequentialHttpInitialApprovalOutcome: ...

    def classify_initial_approval(self) -> SequentialHttpInitialApprovalOutcome: ...

    def decide_response_construction_initial_approval(
        self,
        command: SequentialHttpResponseConstructionInitialApprovalCommand,
    ) -> SequentialHttpInitialApprovalOutcome: ...

    def classify_response_construction_initial_approval(
        self,
    ) -> SequentialHttpInitialApprovalOutcome: ...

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

    def preflight_response_construction_start(
        self,
        command: SequentialHttpResponseConstructionStartCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpConstructionStartIdempotencyInput: ...

    def start_response_construction(
        self,
        command: SequentialHttpResponseConstructionStartCommand,
        *,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
        live_control: SequentialHttpLiveControlPublication,
        response_producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> None: ...

    def abandon(self, reason: SequentialHttpChallengeAbandonReason) -> None: ...

    def close(self) -> None: ...


class SequentialHttpChallengeOwnerFactory(Protocol):
    """Thread-safe non-retaining factory invoked only on the lane thread."""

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


@dataclass(frozen=True, slots=True)
class _InitialApprovalEnvelope:
    command: SequentialHttpInitialApprovalCommand
    reply: _TypedReply[SequentialRunApprovalDecisionResult]


@dataclass(frozen=True, slots=True)
class _InitialApprovalClassificationEnvelope:
    reply: _TypedReply[SequentialRunApprovalDecisionResult]


@dataclass(frozen=True, slots=True)
class _ResponseConstructionInitialApprovalEnvelope:
    command: SequentialHttpResponseConstructionInitialApprovalCommand
    reply: _TypedReply[SequentialRunApprovalDecisionResult]


@dataclass(frozen=True, slots=True)
class _ResponseConstructionInitialApprovalClassificationEnvelope:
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
class _ResponseConstructionStartPreflightEnvelope:
    command: SequentialHttpResponseConstructionStartCommand
    verified_authority_scope: str
    idempotency_key: str
    expected_idempotency_input: SequentialHttpConstructionStartIdempotencyInput
    reply: _TypedReply[SequentialHttpResponseConstructionStartPreflight]


@dataclass(frozen=True, slots=True)
class _ResponseConstructionStartEnvelope:
    preflight: SequentialHttpResponseConstructionStartPreflight
    release_custody: _SequentialHttpResponseConstructionStartReleaseCustody
    response_producer: _SequentialHttpResponseConstructionLaneProducer
    reply: _TypedReply[bool]


@dataclass(frozen=True, slots=True)
class _AbandonEnvelope:
    reason: SequentialHttpChallengeAbandonReason


type _LaneCommand = (
    _InitialApprovalEnvelope
    | _InitialApprovalClassificationEnvelope
    | _ResponseConstructionInitialApprovalEnvelope
    | _ResponseConstructionInitialApprovalClassificationEnvelope
    | _StartPreflightEnvelope
    | _ResponseConstructionStartPreflightEnvelope
    | _StartEnvelope
    | _ResponseConstructionStartEnvelope
    | _AbandonEnvelope
)


__all__ = (
    "SequentialHttpChallengeOwner",
    "SequentialHttpChallengeOwnerFactory",
)
