"""Retry custody for selected-v2 session failure before live transfer."""

from __future__ import annotations

from contextlib import closing, suppress
from os import getpid
from threading import RLock, current_thread, get_ident
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.response_construction_approval_abandon import (
    _complete_approved_response_construction_destination_abandon,
)
from branespace.app.services.agent_runs.sequential.response_construction_challenge_persistence import (
    read_durable_sequential_run_response_construction_challenge,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_recovery import (
    _deposit_pre_live_session_recovery_record as _deposit_pre_live_session_recovery_record,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_recovery import (
    _PreLiveSessionLineageReceipt,
    _PreLiveSessionRecoveryRecord,
    _record_matches_exact_values,
    _SequentialResponseConstructionPreLiveRecoveryAggregate,
    _valid_commit_proof,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_terminal_projection import (
    _SequentialResponseConstructionSessionTerminalProjectionCustody,
)
from branespace.app.services.agent_runs.sequential.session_readback import (
    _strict_session_initialization_readback,
)
from branespace.app.services.computer_executions.live_challenge_owners import (
    LiveComputerChallengeOwnerTransitionCustody,
)
from branespace.data_layer.sqlite.agent_run_delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore

_FAILURE_CLEANUP_GUARD = object()
_FAILURE_CLEANUP_UNAVAILABLE = "selected v2 session failure cleanup is unavailable."


class _SequentialRunResponseConstructionPreLiveSessionCleanupCustody:
    """Retain source cleanup until a committed zero-Move lifecycle is projectable."""

    __slots__ = (
        "_approved_destination",
        "_commit_proof",
        "_currentness",
        "_handoff",
        "_lineage",
        "_lock",
        "_lineage_receipt",
        "_owner_thread_id",
        "_owner_process_id",
        "_owner_thread",
        "_state",
        "_terminal_projection",
        "_transition",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        approved_destination: object,
        commit_proof: tuple[object, ...],
        currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
        handoff: object,
        terminal_projection: _SequentialResponseConstructionSessionTerminalProjectionCustody,
        transition: LiveComputerChallengeOwnerTransitionCustody | None,
        lineage_receipt: _PreLiveSessionLineageReceipt,
    ) -> None:
        if (
            _guard is not _FAILURE_CLEANUP_GUARD
            or not _valid_commit_proof(commit_proof)
            or type(currentness) is not SequentialRunResponseConstructionInitialCurrentnessCustody
            or type(terminal_projection)
            is not _SequentialResponseConstructionSessionTerminalProjectionCustody
            or type(lineage_receipt) is not _PreLiveSessionLineageReceipt
            or lineage_receipt.identity != _pre_live_cleanup_proof_identity(commit_proof)
            or (
                transition is not None
                and type(transition) is not LiveComputerChallengeOwnerTransitionCustody
            )
        ):
            del (
                approved_destination,
                commit_proof,
                currentness,
                handoff,
                terminal_projection,
                transition,
                lineage_receipt,
            )
            raise TypeError(_FAILURE_CLEANUP_UNAVAILABLE) from None
        self._approved_destination = approved_destination
        self._commit_proof = commit_proof
        self._currentness = currentness
        self._handoff = handoff
        self._terminal_projection = terminal_projection
        self._transition = transition
        self._lineage_receipt = lineage_receipt
        self._lineage = (
            "active",
            approved_destination,
            commit_proof,
            currentness,
            handoff,
            terminal_projection,
            transition,
            lineage_receipt,
        )
        self._owner_thread_id = get_ident()
        self._owner_process_id = getpid()
        self._owner_thread = current_thread()
        self._lock = RLock()
        self._state = "ready"
        terminal_projection._bind_pre_live_lineage_receipt(lineage_receipt)
        handoff._deposit_pre_live_cleanup(cleanup=self)

    def _settle(self) -> bool:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state == "settled":
                self._scrub()
                return True
            if self._state not in {"ready", "settling", "cleanup_pending"}:
                raise RuntimeError(_FAILURE_CLEANUP_UNAVAILABLE) from None
        from .response_construction_session_cleanup_lineage import (
            _require_active_pre_live_cleanup_lineage,
        )

        _require_active_pre_live_cleanup_lineage(self)
        with self._lock:
            destination = self._approved_destination
            transition = self._transition
            currentness = self._currentness
            self._state = "settling"
        commit_state = _classify_pre_live_commit(
            terminal=self._terminal_projection,
            proof=self._commit_proof,
        )
        if commit_state == "unknown":
            with self._lock:
                self._state = "cleanup_pending"
            return False
        source_complete = _complete_approved_response_construction_destination_abandon(destination)
        transition_complete = transition is None
        if transition is not None:
            try:
                transition.release()
            except BaseException:
                pass
            else:
                transition_complete = True
        with currentness._lock:
            currentness_complete = currentness._state == "revoked"
            resource_quarantined = currentness._resource_quarantined
        with self._lock:
            if transition_complete and self._transition is transition:
                self._transition = None
            if not (source_complete and currentness_complete and self._transition is None):
                self._state = "cleanup_pending"
                return False
            if commit_state == "committed":
                self._terminal_projection._complete_cleanup(
                    resource_quarantined=resource_quarantined
                )
            else:
                self._terminal_projection._complete_uncommitted_cleanup()
            self._state = "settled"
            self._scrub()
            return True

    def _claim_terminal_projection(self):
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state != "settled":
                raise RuntimeError(_FAILURE_CLEANUP_UNAVAILABLE) from None
            terminal = self._terminal_projection
        return terminal._claim()

    def _acknowledge_terminal_projection(self, result: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            terminal = self._terminal_projection
            if self._state != "settled" or terminal is None:
                raise RuntimeError(_FAILURE_CLEANUP_UNAVAILABLE) from None
        terminal._acknowledge(result)

    def _scrub(self) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state != "settled":
                raise RuntimeError(_FAILURE_CLEANUP_UNAVAILABLE) from None
            lineage = self._lineage
            if type(lineage) is not tuple or not lineage:
                raise RuntimeError(_FAILURE_CLEANUP_UNAVAILABLE) from None
            if lineage[0] == "active" and len(lineage) == 8:
                transition = lineage[6]
                lineage_receipt = lineage[7]
            elif lineage[0] == "settled" and len(lineage) == 4:
                transition = lineage[2]
                lineage_receipt = lineage[3]
            else:
                raise RuntimeError(_FAILURE_CLEANUP_UNAVAILABLE) from None
            self._approved_destination = None
            self._commit_proof = None
            self._currentness = None
            self._handoff = None
            self._transition = None
            self._lineage = (
                "settled",
                self._terminal_projection,
                transition,
                lineage_receipt,
            )

    def _require_thread(self) -> None:
        if (
            getpid() != self._owner_process_id
            or current_thread() is not self._owner_thread
            or get_ident() != self._owner_thread_id
        ):
            raise RuntimeError(_FAILURE_CLEANUP_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        raise TypeError(_FAILURE_CLEANUP_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_FAILURE_CLEANUP_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_FAILURE_CLEANUP_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_FAILURE_CLEANUP_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 pre-live session cleanup token=redacted>"


def _classify_pre_live_commit(*, terminal: object, proof: object) -> str:
    try:
        if (
            type(terminal) is not _SequentialResponseConstructionSessionTerminalProjectionCustody
            or not _valid_commit_proof(proof)
        ):
            return "unknown"
        terminal._require_thread()
        with terminal._lock:
            state = terminal._state
        if state in {"committed", "cleanup_settled", "projection_claimed", "acknowledged"}:
            return "committed"
        if state != "commit_unknown":
            return "unknown"
        (
            app_home,
            challenge,
            receipt,
            job,
            run,
            delegation,
            initiator,
            binding,
            authority_scope,
        ) = proof
        try:
            readback = _strict_session_initialization_readback(
                app_home=app_home,
                expected_job=job,
                expected_run=run,
                expected_delegation=delegation,
                initiator=initiator,
                agent_provider_plugin_id=binding.payload["agent_provider_plugin_id"],
                binding=binding,
                authority_scope=authority_scope,
            )
            durable = read_durable_sequential_run_response_construction_challenge(
                app_home=app_home,
                challenge_id=challenge.challenge_id,
            )
        except BaseException:
            pass
        else:
            if readback == (job, run, delegation) and durable == receipt.challenge:
                terminal._mark_committed()
                return "committed"
            return "unknown"
        try:
            with closing(connect_readonly_database(database_path(app_home))) as connection:
                runtime = SQLiteRuntimeStore(connection)
                retained_job = runtime.get_job(job.id)
                retained_run = runtime.get_run(run.id)
                retained_delegation = SQLiteSequentialRunDelegationStore(connection).get(
                    delegation.delegation_id
                )
            durable = read_durable_sequential_run_response_construction_challenge(
                app_home=app_home,
                challenge_id=challenge.challenge_id,
            )
        except BaseException:
            return "unknown"
        if (
            retained_job is None
            and retained_run is None
            and retained_delegation is None
            and durable == challenge
        ):
            return "not_committed"
        return "unknown"
    except BaseException:
        return "unknown"


def _pre_live_cleanup_proof_identity(proof: object) -> tuple[str, ...]:
    if not _valid_commit_proof(proof):
        raise RuntimeError(_FAILURE_CLEANUP_UNAVAILABLE) from None
    challenge = proof[1]
    return (
        challenge.challenge_id,
        challenge.payload["invocation_id"],
        proof[3].id,
        proof[4].id,
        proof[5].delegation_id,
        proof[7].payload["memory_mode"],
    )


def _mint_pre_live_session_cleanup_custody(
    **values: object,
) -> _SequentialRunResponseConstructionPreLiveSessionCleanupCustody:
    custody = None
    try:
        from .response_construction_session_cleanup import (
            SequentialResponseConstructionSessionInitializationHandoff,
        )

        if (
            type(values.get("handoff"))
            is SequentialResponseConstructionSessionInitializationHandoff
        ):
            custody = _SequentialRunResponseConstructionPreLiveSessionCleanupCustody(
                _guard=_FAILURE_CLEANUP_GUARD,
                **values,
            )
    except BaseException:
        pass
    values = None
    if custody is None:
        raise TypeError(_FAILURE_CLEANUP_UNAVAILABLE) from None
    return custody


def _settle_pre_lifecycle_session_abandon(handoff: object) -> bool:
    """Settle a session attempt proven not to have committed a lifecycle."""

    try:
        from .response_construction_session_cleanup import (
            SequentialResponseConstructionSessionInitializationHandoff,
        )

        if type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff:
            return False
        handoff._require_thread()
        with handoff._lock:
            if handoff._state == "abandoned":
                handoff._scrub_abandoned()
                return True
            if handoff._state not in {"approved_bound", "bound"}:
                return False
            destination = handoff._approved_destination
            transition = handoff._transition
            terminal = handoff._terminal_projection
            aggregate = handoff._pre_live_recovery
        if (
            aggregate is not None
            and type(aggregate) is not _SequentialResponseConstructionPreLiveRecoveryAggregate
        ):
            return False
        if aggregate is not None:
            aggregate._require_thread()
            with aggregate._lock:
                aggregate._require_thread()
                if aggregate._state not in {"new", "abandoned"}:
                    return False
        source_complete = _complete_approved_response_construction_destination_abandon(destination)
        transition_complete = transition is None
        if transition is not None:
            try:
                transition.release()
            except BaseException:
                pass
            else:
                transition_complete = True
        if not (source_complete and transition_complete):
            return False
        if terminal is not None:
            terminal._abandon_uncommitted()
        if aggregate is not None:
            aggregate._abandon_uncommitted()
        with handoff._lock:
            if handoff._approved_destination is not destination:
                return False
            handoff._state = "abandoned"
            handoff._scrub_abandoned()
        return True
    except BaseException:
        return False


def _deposit_pre_live_session_cleanup(handoff: object, *, cleanup: object) -> None:
    handoff._require_thread()  # type: ignore[attr-defined]
    with handoff._lock:  # type: ignore[attr-defined]
        if (
            handoff._state  # type: ignore[attr-defined]
            not in {"bound", "deposited", "published_cleanup_recovery_required"}
            or type(cleanup) is not _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
            or cleanup._terminal_projection is not handoff._terminal_projection  # type: ignore[attr-defined]
            or cleanup._approved_destination is not handoff._approved_destination  # type: ignore[attr-defined]
            or cleanup._transition is not handoff._transition  # type: ignore[attr-defined]
            or type(cleanup._lineage_receipt) is not _PreLiveSessionLineageReceipt
            or (
                handoff._pre_live_lineage_receipt is not None  # type: ignore[attr-defined]
                and handoff._pre_live_lineage_receipt  # type: ignore[attr-defined]
                is not cleanup._lineage_receipt
            )
            or (
                handoff._cleanup is not None  # type: ignore[attr-defined]
                and handoff._cleanup is not cleanup  # type: ignore[attr-defined]
            )
        ):
            raise RuntimeError(_FAILURE_CLEANUP_UNAVAILABLE) from None
        handoff._pre_live_lineage_receipt = cleanup._lineage_receipt  # type: ignore[attr-defined]
        handoff._cleanup = cleanup  # type: ignore[attr-defined]
        handoff._state = "deposited"  # type: ignore[attr-defined]


def _deposit_live_computer_challenge_transition_from_source(
    handoff: object,
    *,
    transition: object,
) -> bool:
    try:
        from .response_construction_session_cleanup import (
            SequentialResponseConstructionSessionInitializationHandoff,
        )

        return (
            type(handoff) is SequentialResponseConstructionSessionInitializationHandoff
            and type(transition) is LiveComputerChallengeOwnerTransitionCustody
            and handoff._deposit_live_transition_from_source(transition)
        )
    except BaseException:
        return False


def _recover_committed_pre_live_session_cleanup(
    handoff: object,
    **values: object,
) -> bool:
    """Retain an exact commit reconciliation path and publish retry custody."""

    try:
        from .response_construction_session_cleanup import (
            SequentialResponseConstructionSessionInitializationHandoff,
        )

        if type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff:
            return False
        app_home = values["app_home"]
        challenge = values["challenge"]
        currentness = values["currentness"]
        receipt = values["receipt"]
        job = values["job"]
        run = values["run"]
        delegation = values["delegation"]
        initiator = values["initiator"]
        binding = values["binding"]
        authority_scope = values["authority_scope"]
        commit_proof = (
            app_home,
            challenge,
            receipt,
            job,
            run,
            delegation,
            initiator,
            binding,
            authority_scope,
        )
        if (
            type(currentness) is not SequentialRunResponseConstructionInitialCurrentnessCustody
            or not _valid_commit_proof(commit_proof)
        ):
            return False
        handoff._require_thread()
        with handoff._lock:
            terminal = handoff._terminal_projection
            destination = handoff._approved_destination
            transition = handoff._transition
            aggregate = handoff._pre_live_recovery
            if (
                handoff._state == "published_cleanup_required"
                and type(handoff._cleanup)
                is _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
            ):
                return True
        if (
            type(terminal) is not _SequentialResponseConstructionSessionTerminalProjectionCustody
            or type(aggregate) is not _SequentialResponseConstructionPreLiveRecoveryAggregate
        ):
            return False
        record = aggregate._claim_record()
        if not _record_matches_exact_values(
            record,
            destination=destination,
            proof=commit_proof,
            currentness=currentness,
            terminal=terminal,
            transition=transition,
        ):
            return False
        terminal._mark_commit_unknown()
        _classify_pre_live_commit(terminal=terminal, proof=commit_proof)
        if _reconcile_pre_live_session_cleanup(handoff):
            return True
        if _publish_pre_live_cleanup_recovery_required(handoff):
            return True
        return _published_or_recoverable_pre_live_cleanup(handoff)
    except BaseException:
        return _published_or_recoverable_pre_live_cleanup(handoff)


def _reconcile_pre_live_session_cleanup(handoff: object) -> bool:
    """Mint or resume the exact cleanup retained by the pre-live aggregate."""

    try:
        from .response_construction_session_cleanup import (
            SequentialResponseConstructionSessionInitializationHandoff,
        )

        if type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff:
            return False
        handoff._require_thread()
        with handoff._lock:
            state = handoff._state
            retained = handoff._cleanup
            aggregate = handoff._pre_live_recovery
        if (
            state == "published_cleanup_required"
            and type(retained) is _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
        ):
            return True
        if (
            state
            not in {
                "bound",
                "deposited",
                "published_cleanup_recovery_required",
            }
            or type(aggregate) is not _SequentialResponseConstructionPreLiveRecoveryAggregate
        ):
            return False
        record = aggregate._claim_record()
        terminal = record.terminal_projection
        terminal._mark_commit_unknown()
        _classify_pre_live_commit(terminal=terminal, proof=record.commit_proof)
        if type(retained) is not _SequentialRunResponseConstructionPreLiveSessionCleanupCustody:
            with suppress(BaseException):
                _mint_pre_live_session_cleanup_custody(
                    approved_destination=record.approved_destination,
                    commit_proof=record.commit_proof,
                    currentness=record.currentness,
                    handoff=handoff,
                    terminal_projection=terminal,
                    transition=record.transition,
                    lineage_receipt=record.lineage_receipt,
                )
            with handoff._lock:
                retained = handoff._cleanup
        if not _cleanup_matches_recovery_record(retained, record=record, handoff=handoff):
            return False
        with suppress(BaseException):
            handoff._deposit_pre_live_cleanup(cleanup=retained)
        with suppress(BaseException):
            handoff._publish_cleanup_required()
        with handoff._lock:
            return handoff._state == "published_cleanup_required" and handoff._cleanup is retained
    except BaseException:
        return False


def _cleanup_matches_recovery_record(
    cleanup: object,
    *,
    record: _PreLiveSessionRecoveryRecord,
    handoff: object,
) -> bool:
    return (
        type(cleanup) is _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
        and cleanup._approved_destination is record.approved_destination
        and cleanup._commit_proof is record.commit_proof
        and cleanup._currentness is record.currentness
        and cleanup._handoff is handoff
        and cleanup._terminal_projection is record.terminal_projection
        and cleanup._transition is record.transition
        and cleanup._lineage_receipt is record.lineage_receipt
    )


def _publish_pre_live_cleanup_recovery_required(handoff: object) -> bool:
    try:
        handoff._require_thread()  # type: ignore[attr-defined]
        with handoff._lock:  # type: ignore[attr-defined]
            aggregate = handoff._pre_live_recovery  # type: ignore[attr-defined]
            state = handoff._state  # type: ignore[attr-defined]
            cleanup = handoff._cleanup  # type: ignore[attr-defined]
        if type(aggregate) is not _SequentialResponseConstructionPreLiveRecoveryAggregate:
            return False
        aggregate._claim_record()
        if state == "published_cleanup_required":
            return type(cleanup) is _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
        if state not in {"bound", "deposited", "published_cleanup_recovery_required"}:
            return False
        if (
            cleanup is not None
            and type(cleanup) is not _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
        ):
            return False
        with handoff._lock:  # type: ignore[attr-defined]
            if handoff._pre_live_recovery is not aggregate:  # type: ignore[attr-defined]
                return False
            handoff._state = "published_cleanup_recovery_required"  # type: ignore[attr-defined]
        return True
    except BaseException:
        return _pre_live_cleanup_recovery_publication_is_authoritative(handoff)


def _pre_live_cleanup_recovery_publication_is_authoritative(handoff: object) -> bool:
    try:
        from .response_construction_session_cleanup import (
            SequentialResponseConstructionSessionInitializationHandoff,
        )

        if type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff:
            return False
        handoff._require_thread()
        with handoff._lock:
            state = handoff._state
            cleanup = handoff._cleanup
            aggregate = handoff._pre_live_recovery
        if (
            state != "published_cleanup_recovery_required"
            or type(aggregate) is not _SequentialResponseConstructionPreLiveRecoveryAggregate
            or (
                cleanup is not None
                and type(cleanup)
                is not _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
            )
        ):
            return False
        aggregate._claim_record()
        return True
    except BaseException:
        return False


def _published_or_recoverable_pre_live_cleanup(handoff: object) -> bool:
    try:
        if _pre_live_cleanup_recovery_publication_is_authoritative(handoff):
            return True
        handoff._require_thread()  # type: ignore[attr-defined]
        with handoff._lock:  # type: ignore[attr-defined]
            state = handoff._state  # type: ignore[attr-defined]
            cleanup = handoff._cleanup  # type: ignore[attr-defined]
        if (
            state == "published_cleanup_required"
            and type(cleanup) is _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
        ):
            return True
        if _reconcile_pre_live_session_cleanup(handoff):
            return True
        return _publish_pre_live_cleanup_recovery_required(handoff)
    except BaseException:
        return False


def _session_initialization_handoff_owns_live_transition(
    handoff: object,
    *,
    transition: object,
) -> bool:
    try:
        from .response_construction_session_cleanup import (
            SequentialResponseConstructionSessionInitializationHandoff,
        )

        return (
            type(handoff) is SequentialResponseConstructionSessionInitializationHandoff
            and type(transition) is LiveComputerChallengeOwnerTransitionCustody
            and handoff._owns_live_transition(transition)
        )
    except BaseException:
        return False


__all__: tuple[str, ...] = ()
