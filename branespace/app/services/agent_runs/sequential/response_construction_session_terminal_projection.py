"""Caller-rooted terminal projection after selected-v2 session cleanup."""

from __future__ import annotations

from contextlib import suppress
from os import getpid
from threading import RLock, current_thread, get_ident
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.response_construction_command_projection import (
    _mint_sequential_response_construction_session_terminal_evidence,
    _project_sequential_response_construction_session_cleanup_terminal,
    project_sequential_response_construction_pre_lifecycle_result,
)
from branespace.app.services.agent_runs.sequential.response_construction_consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
    _SequentialRunResponseConstructionConsumedLiveIdentityFacts,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
)

_TERMINAL_GUARD = object()
_TERMINAL_SCRUB_GUARD = object()
_TERMINAL_UNAVAILABLE = "selected v2 session terminal projection is unavailable."


class _SequentialResponseConstructionSessionTerminalProjectionCustody:
    """Content-free identity retained until cleanup proof and caller ACK."""

    __slots__ = (
        "_identity",
        "_lineage_receipt",
        "_lock",
        "_owner_thread_id",
        "_owner_process_id",
        "_owner_thread",
        "_result",
        "_state",
    )
    __hash__ = None

    def __init__(self, *, _guard: object, **values: str) -> None:
        names = (
            "challenge_id",
            "invocation_id",
            "job_id",
            "run_id",
            "delegation_id",
            "memory_mode",
        )
        if (
            _guard is not _TERMINAL_GUARD
            or set(values) != set(names)
            or any(type(values[name]) is not str or not values[name] for name in names)
            or values["memory_mode"] not in {"disabled", "bound"}
        ):
            del _guard, values
            raise TypeError(_TERMINAL_UNAVAILABLE) from None
        self._identity = tuple(values[name] for name in names)
        self._lineage_receipt = None
        self._result = None
        self._owner_thread_id = get_ident()
        self._owner_process_id = getpid()
        self._owner_thread = current_thread()
        self._lock = RLock()
        self._state = "candidate"

    def _mark_committed(self) -> None:
        self._require_thread()
        with self._lock:
            if self._state in {"candidate", "commit_unknown"}:
                self._state = "committed"
            elif self._state != "committed":
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None

    def _mark_commit_unknown(self) -> None:
        self._require_thread()
        with self._lock:
            if self._state == "candidate":
                self._state = "commit_unknown"
            elif self._state not in {"commit_unknown", "committed"}:
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None

    def _bind_pre_live_lineage_receipt(self, receipt: object) -> None:
        from .response_construction_session_recovery import _PreLiveSessionLineageReceipt

        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                type(receipt) is not _PreLiveSessionLineageReceipt
                or self._state
                not in {
                    "candidate",
                    "commit_unknown",
                    "committed",
                    "cleanup_settled",
                    "projection_claimed",
                    "acknowledged",
                }
                or (self._identity is not None and receipt.identity != self._identity)
                or (self._lineage_receipt is not None and self._lineage_receipt is not receipt)
            ):
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
            self._lineage_receipt = receipt

    def _complete_cleanup(self, *, resource_quarantined: bool) -> None:
        self._require_thread()
        with self._lock:
            if type(resource_quarantined) is not bool:
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
            if self._state == "committed":
                lane = (
                    AgentRunSequentialObservationLaneState.DISABLED
                    if self._memory_mode == "disabled"
                    else AgentRunSequentialObservationLaneState.NOT_RECORDED
                )
                self._result = _project_sequential_response_construction_session_cleanup_terminal(
                    _mint_sequential_response_construction_session_terminal_evidence(
                        challenge_id=self._challenge_id,
                        invocation_id=self._invocation_id,
                        job_id=self._job_id,
                        run_id=self._run_id,
                        delegation_id=self._delegation_id,
                        resource_quarantined=resource_quarantined,
                        observation_lane_state=lane,
                    )
                )
                self._state = "cleanup_settled"
                return
            if self._state not in {"cleanup_settled", "projection_claimed", "acknowledged"}:
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None

    def _complete_uncommitted_cleanup(self) -> None:
        self._require_thread()
        with self._lock:
            if self._state == "commit_unknown":
                self._result = project_sequential_response_construction_pre_lifecycle_result(
                    state=AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE
                )
                self._scrub_identity(_guard=_TERMINAL_SCRUB_GUARD)
                self._state = "cleanup_settled"
                return
            if self._state not in {"cleanup_settled", "projection_claimed", "acknowledged"}:
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None

    def _claim(self) -> AgentRunSequentialResponseConstructionCommandResult:
        self._require_thread()
        with self._lock:
            if (
                self._state not in {"cleanup_settled", "projection_claimed"}
                or type(self._result) is not AgentRunSequentialResponseConstructionCommandResult
            ):
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
            self._state = "projection_claimed"
            return self._result

    def _acknowledge(self, result: object) -> None:
        self._require_thread()
        with self._lock:
            if result is not self._result or self._state not in {
                "projection_claimed",
                "acknowledged",
            }:
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
            self._scrub_identity(_guard=_TERMINAL_SCRUB_GUARD)
            self._state = "acknowledged"

    def _abandon_uncommitted(self) -> None:
        self._require_thread()
        with self._lock:
            if self._state == "abandoned":
                self._scrub_identity(_guard=_TERMINAL_SCRUB_GUARD)
                return
            if self._state != "candidate":
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
            self._scrub_identity(_guard=_TERMINAL_SCRUB_GUARD)
            self._state = "abandoned"

    def _discard_initialized(self) -> None:
        self._require_thread()
        with self._lock:
            if self._state == "initialized":
                self._scrub_identity(_guard=_TERMINAL_SCRUB_GUARD)
                return
            if self._state != "committed":
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
            self._scrub_identity(_guard=_TERMINAL_SCRUB_GUARD)
            self._state = "initialized"

    def _scrub_identity(self, *, _guard: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if _guard is not _TERMINAL_SCRUB_GUARD or self._state not in {
                "candidate",
                "commit_unknown",
                "committed",
                "projection_claimed",
                "acknowledged",
                "initialized",
                "abandoned",
            }:
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
            self._identity = None

    @property
    def _challenge_id(self) -> str | None:
        return None if self._identity is None else self._identity[0]

    @property
    def _invocation_id(self) -> str | None:
        return None if self._identity is None else self._identity[1]

    @property
    def _job_id(self) -> str | None:
        return None if self._identity is None else self._identity[2]

    @property
    def _run_id(self) -> str | None:
        return None if self._identity is None else self._identity[3]

    @property
    def _delegation_id(self) -> str | None:
        return None if self._identity is None else self._identity[4]

    @property
    def _memory_mode(self) -> str | None:
        return None if self._identity is None else self._identity[5]

    def _require_thread(self) -> None:
        if (
            getpid() != self._owner_process_id
            or current_thread() is not self._owner_thread
            or get_ident() != self._owner_thread_id
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        raise TypeError(_TERMINAL_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_TERMINAL_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_TERMINAL_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_TERMINAL_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 session terminal projection content-free>"


def _mint_session_terminal_projection_candidate(
    **values: str,
) -> _SequentialResponseConstructionSessionTerminalProjectionCustody:
    custody = None
    with suppress(BaseException):
        custody = _SequentialResponseConstructionSessionTerminalProjectionCustody(
            _guard=_TERMINAL_GUARD,
            **values,
        )
    values = None
    if custody is None:
        raise TypeError(_TERMINAL_UNAVAILABLE) from None
    return custody


def _require_live_matches_terminal_candidate(
    terminal: object,
    *,
    live: object,
) -> bool:
    try:
        if (
            type(terminal) is not _SequentialResponseConstructionSessionTerminalProjectionCustody
            or type(live) is not SequentialRunResponseConstructionConsumedLiveCustody
        ):
            return False
        terminal._require_thread()
        with terminal._lock, live._lock:
            identity = live._identity
            return (
                terminal._state == "committed"
                and type(identity) is _SequentialRunResponseConstructionConsumedLiveIdentityFacts
                and terminal._challenge_id == identity.challenge_id
                and terminal._invocation_id == identity.invocation_id
                and terminal._job_id == identity.job_id
                and terminal._run_id == identity.run_id
                and terminal._delegation_id == identity.delegation_id
                and terminal._memory_mode == identity.memory_mode
            )
    except BaseException:
        return False


def _bind_session_terminal_candidate(handoff: object, **values: str) -> None:
    from .response_construction_session_recovery import (
        _open_pre_live_session_recovery_aggregate,
        _SequentialResponseConstructionPreLiveRecoveryAggregate,
    )

    handoff._require_thread()  # type: ignore[attr-defined]
    with handoff._lock:  # type: ignore[attr-defined]
        if (
            handoff._state != "bound"  # type: ignore[attr-defined]
            or values.get("challenge_id") != handoff._challenge_id  # type: ignore[attr-defined]
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        if handoff._terminal_projection is None:  # type: ignore[attr-defined]
            handoff._terminal_projection = _mint_session_terminal_projection_candidate(  # type: ignore[attr-defined]
                **values
            )
        terminal = handoff._terminal_projection  # type: ignore[attr-defined]
        if (
            type(terminal) is not _SequentialResponseConstructionSessionTerminalProjectionCustody
            or terminal._state not in {"candidate", "commit_unknown", "committed"}
            or any(getattr(terminal, f"_{name}") != value for name, value in values.items())
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        aggregate = handoff._pre_live_recovery  # type: ignore[attr-defined]
        if aggregate is None:
            handoff._pre_live_recovery = _open_pre_live_session_recovery_aggregate(  # type: ignore[attr-defined]
                handoff=handoff,
                terminal_projection=terminal,
            )
        elif (
            type(aggregate) is not _SequentialResponseConstructionPreLiveRecoveryAggregate
            or aggregate._handoff is not handoff
            or aggregate._terminal_projection is not terminal
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None


def _mark_session_terminal_candidate_committed(handoff: object) -> None:
    handoff._require_thread()  # type: ignore[attr-defined]
    with handoff._lock:  # type: ignore[attr-defined]
        terminal = handoff._terminal_projection  # type: ignore[attr-defined]
        if (
            handoff._state not in {"bound", "deposited"}  # type: ignore[attr-defined]
            or type(terminal) is not _SequentialResponseConstructionSessionTerminalProjectionCustody
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
    terminal._mark_committed()


def _mark_session_terminal_candidate_commit_unknown(handoff: object) -> None:
    handoff._require_thread()  # type: ignore[attr-defined]
    with handoff._lock:  # type: ignore[attr-defined]
        terminal = handoff._terminal_projection  # type: ignore[attr-defined]
        if (
            handoff._state not in {"bound", "deposited"}  # type: ignore[attr-defined]
            or type(terminal) is not _SequentialResponseConstructionSessionTerminalProjectionCustody
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
    terminal._mark_commit_unknown()


def _session_terminal_candidate_is_commit_unknown(handoff: object) -> bool:
    try:
        handoff._require_thread()  # type: ignore[attr-defined]
        with handoff._lock:  # type: ignore[attr-defined]
            terminal = handoff._terminal_projection  # type: ignore[attr-defined]
            if (
                type(terminal)
                is not _SequentialResponseConstructionSessionTerminalProjectionCustody
            ):
                return False
            terminal._require_thread()
            with terminal._lock:
                return terminal._state == "commit_unknown"
    except BaseException:
        return False


def _session_terminal_candidate_is_committed(handoff: object) -> bool:
    try:
        handoff._require_thread()  # type: ignore[attr-defined]
        with handoff._lock:  # type: ignore[attr-defined]
            terminal = handoff._terminal_projection  # type: ignore[attr-defined]
            if (
                type(terminal)
                is not _SequentialResponseConstructionSessionTerminalProjectionCustody
            ):
                return False
            terminal._require_thread()
            with terminal._lock:
                return terminal._state in {
                    "committed",
                    "cleanup_settled",
                    "projection_claimed",
                    "acknowledged",
                }
    except BaseException:
        return False


def _claim_session_terminal_candidate_source(
    handoff: object,
) -> _SequentialResponseConstructionSessionTerminalProjectionCustody:
    handoff._require_thread()  # type: ignore[attr-defined]
    with handoff._lock:  # type: ignore[attr-defined]
        terminal = handoff._terminal_projection  # type: ignore[attr-defined]
        if (
            handoff._state not in {"bound", "deposited"}  # type: ignore[attr-defined]
            or type(terminal) is not _SequentialResponseConstructionSessionTerminalProjectionCustody
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        return terminal


def _claim_session_cleanup_terminal_projection(handoff: object):
    from .response_construction_session_cleanup import (
        SequentialRunResponseConstructionSessionCleanupCustody,
    )
    from .response_construction_session_failure_cleanup import (
        _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
    )

    handoff._require_thread()  # type: ignore[attr-defined]
    with handoff._lock:  # type: ignore[attr-defined]
        if handoff._state not in {  # type: ignore[attr-defined]
            "cleanup_adopted",
            "terminal_projection_claimed",
        }:
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        cleanup = handoff._cleanup  # type: ignore[attr-defined]
        retained_result = handoff._terminal_result  # type: ignore[attr-defined]
        terminal = handoff._terminal_projection  # type: ignore[attr-defined]
        state = handoff._state  # type: ignore[attr-defined]
    if (
        state == "terminal_projection_claimed"
        and type(retained_result) is AgentRunSequentialResponseConstructionCommandResult
        and type(cleanup)
        in {
            SequentialRunResponseConstructionSessionCleanupCustody,
            _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
        }
        and cleanup._terminal_projection is terminal
        and type(terminal) is _SequentialResponseConstructionSessionTerminalProjectionCustody
    ):
        cleanup._require_thread()
        with cleanup._lock:
            cleanup._require_thread()
            cleanup_settled = (
                cleanup._settled
                if type(cleanup) is SequentialRunResponseConstructionSessionCleanupCustody
                else cleanup._state == "settled"
            )
            cleanup_terminal = cleanup._terminal_projection
        if not cleanup_settled or cleanup_terminal is not terminal:
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        terminal._require_thread()
        with terminal._lock:
            terminal._require_thread()
            if terminal._state == "acknowledged" and terminal._result is retained_result:
                return retained_result
    result = cleanup._claim_terminal_projection()
    with handoff._lock:  # type: ignore[attr-defined]
        if cleanup is not handoff._cleanup or handoff._state not in {  # type: ignore[attr-defined]
            "cleanup_adopted",
            "terminal_projection_claimed",
        }:
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        handoff._terminal_result = result  # type: ignore[attr-defined]
        handoff._state = "terminal_projection_claimed"  # type: ignore[attr-defined]
        return result


def _acknowledge_initialized_session_handoff(handoff: object, *, live: object) -> None:
    handoff._require_thread()  # type: ignore[attr-defined]
    with handoff._lock:  # type: ignore[attr-defined]
        if handoff._state == "acknowledged":  # type: ignore[attr-defined]
            if (
                type(live) is not SequentialRunResponseConstructionConsumedLiveCustody
                or live._session_initialization_ack_seal is not handoff._initialized_ack_seal  # type: ignore[attr-defined]
            ):
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
            handoff._scrub_initialized_acknowledgement()  # type: ignore[attr-defined]
            return
        if (
            handoff._state != "claimed_initialized"  # type: ignore[attr-defined]
            or live is not handoff._live  # type: ignore[attr-defined]
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        approved = handoff._approved_destination  # type: ignore[attr-defined]
        cleanup = handoff._cleanup  # type: ignore[attr-defined]
    approved._acknowledge_session_initialization(
        handoff=handoff,
        live=live,
        cleanup=cleanup,
    )
    with handoff._lock:  # type: ignore[attr-defined]
        if (
            handoff._state != "claimed_initialized"  # type: ignore[attr-defined]
            or live is not handoff._live  # type: ignore[attr-defined]
            or cleanup is not handoff._cleanup  # type: ignore[attr-defined]
            or approved is not handoff._approved_destination  # type: ignore[attr-defined]
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        handoff._state = "acknowledged"  # type: ignore[attr-defined]
        handoff._scrub_initialized_acknowledgement()  # type: ignore[attr-defined]


def _deposit_session_live_cleanup(handoff: object, *, live: object, cleanup: object) -> None:
    from .response_construction_session_cleanup import (
        SequentialRunResponseConstructionSessionCleanupCustody,
    )
    from .response_construction_session_cleanup_lineage import (
        _bind_full_cleanup_initialization_ack_seal,
    )

    handoff._require_thread()  # type: ignore[attr-defined]
    with handoff._lock:  # type: ignore[attr-defined]
        if (
            handoff._state not in {"bound", "deposited"}  # type: ignore[attr-defined]
            or type(live) is not SequentialRunResponseConstructionConsumedLiveCustody
            or type(cleanup) is not SequentialRunResponseConstructionSessionCleanupCustody
            or live._identity.challenge_id != handoff._challenge_id  # type: ignore[attr-defined]
            or (
                handoff._live is not None  # type: ignore[attr-defined]
                and handoff._live is not live  # type: ignore[attr-defined]
            )
            or (
                handoff._cleanup is not None  # type: ignore[attr-defined]
                and handoff._cleanup is not cleanup  # type: ignore[attr-defined]
            )
            or cleanup._transition is not handoff._transition  # type: ignore[attr-defined]
            or cleanup._terminal_projection is not handoff._terminal_projection  # type: ignore[attr-defined]
            or not _require_live_matches_terminal_candidate(
                handoff._terminal_projection,  # type: ignore[attr-defined]
                live=live,
            )
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        handoff._live = live  # type: ignore[attr-defined]
        _bind_full_cleanup_initialization_ack_seal(
            cleanup,
            seal=handoff._initialized_ack_seal,  # type: ignore[attr-defined]
        )
        handoff._cleanup = cleanup  # type: ignore[attr-defined]
        live._session_initialization_ack_seal = handoff._initialized_ack_seal  # type: ignore[attr-defined]
        handoff._state = "deposited"  # type: ignore[attr-defined]


def _acknowledge_session_cleanup_terminal_projection(
    handoff: object,
    *,
    result: object,
) -> None:
    from .response_construction_session_cleanup import (
        SequentialRunResponseConstructionSessionCleanupCustody,
    )
    from .response_construction_session_failure_cleanup import (
        _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
    )

    handoff._require_thread()  # type: ignore[attr-defined]
    with handoff._lock:  # type: ignore[attr-defined]
        if handoff._state == "terminal_projection_acknowledged":  # type: ignore[attr-defined]
            if result is not handoff._terminal_result:  # type: ignore[attr-defined]
                raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
            handoff._scrub_terminal_acknowledgement()  # type: ignore[attr-defined]
            return
        if (
            handoff._state != "terminal_projection_claimed"  # type: ignore[attr-defined]
            or result is not handoff._terminal_result  # type: ignore[attr-defined]
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        cleanup = handoff._cleanup  # type: ignore[attr-defined]
        approved = handoff._approved_destination  # type: ignore[attr-defined]
        live = handoff._live  # type: ignore[attr-defined]
    if type(cleanup) is SequentialRunResponseConstructionSessionCleanupCustody:
        if type(live) is not SequentialRunResponseConstructionConsumedLiveCustody:
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        approved._acknowledge_session_initialization(
            handoff=handoff,
            live=live,
            cleanup=cleanup,
        )
    elif type(cleanup) is not _SequentialRunResponseConstructionPreLiveSessionCleanupCustody:
        raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
    cleanup._acknowledge_terminal_projection(result)
    with handoff._lock:  # type: ignore[attr-defined]
        if cleanup is not handoff._cleanup or result is not handoff._terminal_result:  # type: ignore[attr-defined]
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        handoff._state = "terminal_projection_acknowledged"  # type: ignore[attr-defined]
        handoff._scrub_terminal_acknowledgement()  # type: ignore[attr-defined]


def _settle_post_live_cleanup_without_live(
    custody: object,
    *,
    transition: object,
    transition_cleared: bool,
) -> bool:
    from .response_construction_session_cleanup import (
        SequentialRunResponseConstructionSessionCleanupCustody,
    )

    if type(custody) is not SequentialRunResponseConstructionSessionCleanupCustody:
        raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
    with custody._lock:
        if transition_cleared and custody._transition is transition:
            custody._transition = None
        if custody._transition is not None or custody._live is not None:
            return False
        custody._currentness = None
        custody._registry_owned = False
        custody._terminal_projection._complete_cleanup(
            resource_quarantined=custody._resource_quarantined,
        )
        custody._settled = True
        custody._scrub_settled_cleanup_aliases()
        return True


def _claim_post_live_cleanup_terminal_projection(custody: object):
    custody._require_thread()  # type: ignore[attr-defined]
    with custody._lock:  # type: ignore[attr-defined]
        custody._require_thread()  # type: ignore[attr-defined]
        if (
            not custody._settled  # type: ignore[attr-defined]
            or custody._completed_for_initialized_handoff  # type: ignore[attr-defined]
            or custody._terminal_projection is None  # type: ignore[attr-defined]
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        terminal = custody._terminal_projection  # type: ignore[attr-defined]
    return terminal._claim()


def _acknowledge_post_live_cleanup_terminal_projection(
    custody: object,
    *,
    result: object,
) -> None:
    custody._require_thread()  # type: ignore[attr-defined]
    with custody._lock:  # type: ignore[attr-defined]
        custody._require_thread()  # type: ignore[attr-defined]
        if (
            not custody._settled  # type: ignore[attr-defined]
            or custody._terminal_projection is None  # type: ignore[attr-defined]
        ):
            raise RuntimeError(_TERMINAL_UNAVAILABLE) from None
        terminal = custody._terminal_projection  # type: ignore[attr-defined]
    terminal._acknowledge(result)


__all__: tuple[str, ...] = ()
