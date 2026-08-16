"""Private lane-serialized ADR-125 HTTP terminal release custody."""

from __future__ import annotations

from typing import NoReturn

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SequentialHttpChallengeLaneState,
    SequentialHttpChallengeOwnerUnavailableError,
)
from branespace.app.services.agent_runs.sequential.http_challenge_idempotency_gates import (
    SequentialHttpResponseConstructionStartPreflight,
)
from branespace.app.services.agent_runs.sequential.http_command_idempotency import (
    SequentialHttpFreshRowDisposition,
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_idempotency import (
    _KNOWN_FAILURE_STATES as _RESPONSE_CONSTRUCTION_KNOWN_FAILURE_STATES,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_idempotency import (
    SequentialHttpConstructionIdempotencyReservationEvidence,
    SequentialHttpConstructionIdempotencyTerminalEvidence,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
)

_RELEASE_CUSTODY_SEAL = object()
_RELEASE = object()
_MAX_PENDING_PREFLIGHTS = 16


class _SequentialHttpResponseConstructionReleaseLaneState:
    """All selected-v2 state held below one existing lane lock."""

    __slots__ = (
        "idempotency_coordinator",
        "release_custody",
        "reservation",
        "selected",
        "start_preflight",
        "start_preflights",
        "terminal_evidence",
        "terminal_handoff_attempted",
        "terminal_attempted",
    )

    def __init__(self, *, selected: bool) -> None:
        if type(selected) is not bool:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self.selected = selected
        self.start_preflights: set[SequentialHttpResponseConstructionStartPreflight] = set()
        self.start_preflight: SequentialHttpResponseConstructionStartPreflight | None = None
        self.reservation: SequentialHttpConstructionIdempotencyReservationEvidence | None = None
        self.idempotency_coordinator: SequentialHttpIdempotencyCoordinator | None = None
        self.release_custody: _SequentialHttpResponseConstructionStartReleaseCustody | None = None
        self.terminal_attempted = False
        self.terminal_evidence: SequentialHttpConstructionIdempotencyTerminalEvidence | None = None
        self.terminal_handoff_attempted = False

    def close(self) -> None:
        self.start_preflights.clear()
        self.start_preflight = None
        self.reservation = None
        self.idempotency_coordinator = None
        self.release_custody = None
        self.terminal_evidence = None
        self.terminal_handoff_attempted = False


class _SequentialHttpResponseConstructionStartReleaseCustody:
    """Private one-use authority for one selected-v2 terminal row attempt."""

    __slots__ = (
        "__idempotency_coordinator",
        "__lane",
        "__preflight",
        "__reservation",
    )

    def __init__(
        self,
        *,
        lane: _SequentialHttpResponseConstructionReleaseLaneMixin,
        preflight: SequentialHttpResponseConstructionStartPreflight,
        reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
        idempotency_coordinator: SequentialHttpIdempotencyCoordinator,
        _seal: object,
    ) -> None:
        if (
            _seal is not _RELEASE_CUSTODY_SEAL
            or not isinstance(
                lane,
                _SequentialHttpResponseConstructionReleaseLaneMixin,
            )
            or type(preflight) is not SequentialHttpResponseConstructionStartPreflight
            or type(reservation) is not SequentialHttpConstructionIdempotencyReservationEvidence
            or type(idempotency_coordinator) is not SequentialHttpIdempotencyCoordinator
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self.__lane = lane
        self.__preflight = preflight
        self.__reservation = reservation
        self.__idempotency_coordinator = idempotency_coordinator

    def claim_release(
        self,
        *,
        now: str,
    ) -> SequentialHttpConstructionIdempotencyTerminalEvidence:
        terminal = self.__terminalize(action=_RELEASE, now=now)
        del self, now
        if terminal is None:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        return terminal

    def fail(
        self,
        *,
        failure_state: AgentRunSequentialResponseConstructionCommandResultState,
        now: str,
    ) -> SequentialHttpConstructionIdempotencyTerminalEvidence:
        terminal = self.__terminalize(action=failure_state, now=now)
        del self, failure_state, now
        if terminal is None:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        return terminal

    def _admits_response_construction_operation(
        self,
        value: SequentialHttpConstructionStartIdempotencyInput,
    ) -> bool:
        try:
            return self.__lane._admits_response_construction_operation(
                custody=self,
                value=value,
            )
        except BaseException:
            return False

    def _claim_terminal_handoff(
        self,
        evidence: SequentialHttpConstructionIdempotencyTerminalEvidence,
    ) -> bool:
        try:
            return self.__lane._claim_response_construction_terminal_handoff(
                custody=self,
                evidence=evidence,
            )
        except BaseException:
            return False

    def __terminalize(
        self,
        *,
        action: object,
        now: str,
    ) -> SequentialHttpConstructionIdempotencyTerminalEvidence | None:
        try:
            return self.__lane._terminalize_response_construction_start(
                custody=self,
                action=action,
                now=now,
            )
        except BaseException as error:
            BaseException.__setattr__(error, "__traceback__", None)
            BaseException.__setattr__(error, "__context__", None)
            BaseException.__setattr__(error, "__cause__", None)
            del error, self, action, now
            return None

    def _matches(
        self,
        *,
        lane: _SequentialHttpResponseConstructionReleaseLaneMixin,
        preflight: SequentialHttpResponseConstructionStartPreflight,
        reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
        idempotency_coordinator: SequentialHttpIdempotencyCoordinator,
    ) -> bool:
        return (
            lane is self.__lane
            and preflight is self.__preflight
            and reservation is self.__reservation
            and idempotency_coordinator is self.__idempotency_coordinator
        )

    def __repr__(self) -> str:
        return "<selected-v2 HTTP start-release custody material=redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)


class _SequentialHttpResponseConstructionReleaseLaneMixin:
    """Narrow selected-v2 extension evaluated under the host lane lock."""

    __slots__ = ()

    def _register_response_construction_start_preflight(
        self,
        preflight: SequentialHttpResponseConstructionStartPreflight,
    ) -> None:
        challenge_id = _preflight_challenge_id(preflight)
        if challenge_id is None:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        state = self._response_construction_release_state  # type: ignore[attr-defined]
        with self._lock:  # type: ignore[attr-defined]
            if (
                not state.selected
                or self._state is not SequentialHttpChallengeLaneState.PREPARED  # type: ignore[attr-defined]
                or self._shutdown_requested  # type: ignore[attr-defined]
                or self._start_reserved  # type: ignore[attr-defined]
                or self._challenge_id != challenge_id  # type: ignore[attr-defined]
                or len(state.start_preflights) >= _MAX_PENDING_PREFLIGHTS
            ):
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            state.start_preflights.add(preflight)

    def _mint_response_construction_start_release_custody(
        self,
        *,
        preflight: SequentialHttpResponseConstructionStartPreflight,
        reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
        idempotency_coordinator: SequentialHttpIdempotencyCoordinator,
    ) -> _SequentialHttpResponseConstructionStartReleaseCustody:
        challenge_id = _mint_challenge_id(
            preflight=preflight,
            reservation=reservation,
            idempotency_coordinator=idempotency_coordinator,
        )
        if challenge_id is None:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        state = self._response_construction_release_state  # type: ignore[attr-defined]
        with self._lock:  # type: ignore[attr-defined]
            if (
                not state.selected
                or self._state is not SequentialHttpChallengeLaneState.PREPARED  # type: ignore[attr-defined]
                or self._shutdown_requested  # type: ignore[attr-defined]
                or self._start_reserved  # type: ignore[attr-defined]
                or self._challenge_id != challenge_id  # type: ignore[attr-defined]
                or self._start_preflights  # type: ignore[attr-defined]
                or preflight not in state.start_preflights
                or state.start_preflight is not None
                or state.reservation is not None
                or state.idempotency_coordinator is not None
                or state.release_custody is not None
                or state.terminal_attempted
                or state.terminal_evidence is not None
                or state.terminal_handoff_attempted
            ):
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            custody = _SequentialHttpResponseConstructionStartReleaseCustody(
                lane=self,
                preflight=preflight,
                reservation=reservation,
                idempotency_coordinator=idempotency_coordinator,
                _seal=_RELEASE_CUSTODY_SEAL,
            )
            state.start_preflight = preflight
            state.start_preflights.clear()
            state.reservation = reservation
            state.idempotency_coordinator = idempotency_coordinator
            state.release_custody = custody
            self._start_reserved = True  # type: ignore[attr-defined]
            self._state = SequentialHttpChallengeLaneState.CLAIMED  # type: ignore[attr-defined]
            return custody

    def _terminalize_response_construction_start(
        self,
        *,
        custody: _SequentialHttpResponseConstructionStartReleaseCustody,
        action: object,
        now: str,
    ) -> SequentialHttpConstructionIdempotencyTerminalEvidence:
        if action is not _RELEASE and (
            type(action) is not AgentRunSequentialResponseConstructionCommandResultState
            or action not in _RESPONSE_CONSTRUCTION_KNOWN_FAILURE_STATES
        ):
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)

        state = self._response_construction_release_state  # type: ignore[attr-defined]
        with self._lock:  # type: ignore[attr-defined]
            preflight = state.start_preflight
            reservation = state.reservation
            coordinator = state.idempotency_coordinator
            if (
                type(custody) is not _SequentialHttpResponseConstructionStartReleaseCustody
                or self._state is not SequentialHttpChallengeLaneState.CLAIMED  # type: ignore[attr-defined]
                or self._shutdown_requested  # type: ignore[attr-defined]
                or custody is not state.release_custody
                or type(preflight) is not SequentialHttpResponseConstructionStartPreflight
                or type(reservation) is not SequentialHttpConstructionIdempotencyReservationEvidence
                or type(coordinator) is not SequentialHttpIdempotencyCoordinator
                or not custody._matches(
                    lane=self,
                    preflight=preflight,
                    reservation=reservation,
                    idempotency_coordinator=coordinator,
                )
                or state.terminal_attempted
                or not _reservation_matches_preflight(preflight, reservation)
            ):
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            state.terminal_attempted = True
            if action is _RELEASE:
                terminal = coordinator.claim_construction_start_release(
                    reservation=reservation,
                    now=now,
                )
                expected = SequentialHttpFreshRowDisposition.COMPLETED
            else:
                terminal = coordinator.fail_construction_start(
                    reservation=reservation,
                    failure_state=action,  # type: ignore[arg-type]
                    now=now,
                )
                expected = SequentialHttpFreshRowDisposition.FAILED
            if (
                type(terminal) is not SequentialHttpConstructionIdempotencyTerminalEvidence
                or terminal.requested_disposition is not expected
            ):
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            state.terminal_evidence = terminal
            return terminal

    def _admits_response_construction_operation(
        self,
        *,
        custody: _SequentialHttpResponseConstructionStartReleaseCustody,
        value: SequentialHttpConstructionStartIdempotencyInput,
    ) -> bool:
        state = self._response_construction_release_state  # type: ignore[attr-defined]
        with self._lock:  # type: ignore[attr-defined]
            preflight = state.start_preflight
            reservation = state.reservation
            coordinator = state.idempotency_coordinator
            return (
                type(custody) is _SequentialHttpResponseConstructionStartReleaseCustody
                and type(value) is SequentialHttpConstructionStartIdempotencyInput
                and self._state is SequentialHttpChallengeLaneState.CLAIMED  # type: ignore[attr-defined]
                and not self._shutdown_requested  # type: ignore[attr-defined]
                and custody is state.release_custody
                and type(preflight) is SequentialHttpResponseConstructionStartPreflight
                and type(reservation) is SequentialHttpConstructionIdempotencyReservationEvidence
                and type(coordinator) is SequentialHttpIdempotencyCoordinator
                and not state.terminal_attempted
                and custody._matches(
                    lane=self,
                    preflight=preflight,
                    reservation=reservation,
                    idempotency_coordinator=coordinator,
                )
                and preflight.idempotency_input == value
                and reservation.command_input == value
                and _reservation_matches_preflight(preflight, reservation)
            )

    def _claim_response_construction_terminal_handoff(
        self,
        *,
        custody: _SequentialHttpResponseConstructionStartReleaseCustody,
        evidence: SequentialHttpConstructionIdempotencyTerminalEvidence,
    ) -> bool:
        state = self._response_construction_release_state  # type: ignore[attr-defined]
        with self._lock:  # type: ignore[attr-defined]
            if (
                type(custody) is not _SequentialHttpResponseConstructionStartReleaseCustody
                or type(evidence) is not SequentialHttpConstructionIdempotencyTerminalEvidence
                or custody is not state.release_custody
                or evidence is not state.terminal_evidence
                or not state.terminal_attempted
                or state.terminal_handoff_attempted
                or not evidence.finalization_proven
            ):
                return False
            state.terminal_handoff_attempted = True
            return True


def _new_response_construction_release_lane_state(
    *,
    selected: bool,
) -> _SequentialHttpResponseConstructionReleaseLaneState:
    return _SequentialHttpResponseConstructionReleaseLaneState(selected=selected)


def _preflight_challenge_id(value: object) -> str | None:
    if type(value) is not SequentialHttpResponseConstructionStartPreflight:
        return None
    try:
        return value.idempotency_input.challenge_id
    except Exception:
        return None


def _mint_challenge_id(
    *,
    preflight: object,
    reservation: object,
    idempotency_coordinator: object,
) -> str | None:
    try:
        if (
            type(preflight) is not SequentialHttpResponseConstructionStartPreflight
            or type(reservation) is not SequentialHttpConstructionIdempotencyReservationEvidence
            or type(idempotency_coordinator) is not SequentialHttpIdempotencyCoordinator
        ):
            return None
        preflight._require_fresh_reservation(reservation)
        if reservation._coordinator_identity is not idempotency_coordinator._construction_identity:
            return None
        return preflight.idempotency_input.challenge_id
    except Exception:
        return None


def _reservation_matches_preflight(
    preflight: SequentialHttpResponseConstructionStartPreflight,
    reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
) -> bool:
    try:
        preflight._require_fresh_reservation(reservation)
    except Exception:
        return False
    return True


__all__: tuple[str, ...] = ()
