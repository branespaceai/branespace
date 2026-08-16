"""Construction and dispatch helpers for selected-v2 session cleanup custody."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path

from branespace.app.services.agent_runs.sequential.response_construction_consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
    _SequentialRunResponseConstructionConsumedLiveIdentityFacts,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_cleanup_lineage import (
    _full_cleanup_lineage_is_exact,
    _pre_live_cleanup_lineage_is_exact,
)
from branespace.app.services.agent_runs.sequential.response_construction_session_terminal_projection import (
    _SequentialResponseConstructionSessionTerminalProjectionCustody,
)
from branespace.app.services.computer_executions.live_challenge_owners import (
    LiveComputerChallengeOwnerTransitionCustody,
)

_CLEANUP_UNAVAILABLE = "selected v2 session cleanup custody is unavailable."


def _mint_sequential_response_construction_session_cleanup_custody(
    *,
    app_home: Path,
    authority_scope: str,
    physical_resource_lock_id: str,
    challenge_id: str,
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
    live: SequentialRunResponseConstructionConsumedLiveCustody,
    terminal_projection: _SequentialResponseConstructionSessionTerminalProjectionCustody,
    transition: LiveComputerChallengeOwnerTransitionCustody | None,
    registry_owned: bool,
):
    from .response_construction_session_cleanup import (
        _CLEANUP_GUARD,
        SequentialRunResponseConstructionSessionCleanupCustody,
    )

    minted = None
    with suppress(BaseException):
        minted = SequentialRunResponseConstructionSessionCleanupCustody(
            _guard=_CLEANUP_GUARD,
            app_home=app_home,
            authority_scope=authority_scope,
            physical_resource_lock_id=physical_resource_lock_id,
            challenge_id=challenge_id,
            currentness=currentness,
            live=live,
            terminal_projection=terminal_projection,
            transition=transition,
            registry_owned=registry_owned,
        )
    del (
        app_home,
        authority_scope,
        physical_resource_lock_id,
        challenge_id,
        currentness,
        live,
        terminal_projection,
        transition,
        registry_owned,
    )
    if minted is None:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None
    return minted


def _settle_sequential_response_construction_session_cleanup(custody: object) -> bool:
    from .response_construction_session_cleanup import (
        SequentialRunResponseConstructionSessionCleanupCustody,
    )
    from .response_construction_session_failure_cleanup import (
        _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
    )

    if type(custody) not in {
        SequentialRunResponseConstructionSessionCleanupCustody,
        _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
    }:
        raise TypeError(_CLEANUP_UNAVAILABLE) from None
    return custody._settle()  # type: ignore[attr-defined,no-any-return]


def _authoritative_session_initialization_publication_state(
    handoff: object,
    *,
    destination: object | None,
) -> str | None:
    from .response_construction_initial_challenge_contracts import (
        ApprovedSequentialRunResponseConstructionInitialChallenge,
    )
    from .response_construction_session_cleanup import (
        SequentialResponseConstructionSessionInitializationHandoff,
        SequentialRunResponseConstructionSessionCleanupCustody,
    )
    from .response_construction_session_failure_cleanup import (
        _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
    )
    from .response_construction_session_recovery import (
        _SequentialResponseConstructionPreLiveRecoveryAggregate,
    )

    if type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff:
        return None
    handoff._require_thread()
    with handoff._lock:
        handoff._require_thread()
        retained_destination = handoff._approved_destination
        state = handoff._state
        challenge_id = handoff._challenge_id
        live = handoff._live
        cleanup = handoff._cleanup
        aggregate = handoff._pre_live_recovery
        terminal = handoff._terminal_projection
        terminal_result = handoff._terminal_result
        transition = handoff._transition
        initialized_ack_seal = handoff._initialized_ack_seal
        pre_live_lineage_receipt = handoff._pre_live_lineage_receipt
    if type(
        retained_destination
    ) is not ApprovedSequentialRunResponseConstructionInitialChallenge or (
        destination is not None and destination is not retained_destination
    ):
        return None
    try:
        exact_lineage = _retained_terminal_lineage_is_exact(
            handoff=handoff,
            retained_destination=retained_destination,
            state=state,
            challenge_id=challenge_id,
            live=live,
            cleanup=cleanup,
            aggregate=aggregate,
            terminal=terminal,
            handoff_terminal_result=terminal_result,
            transition=transition,
            initialized_ack_seal=initialized_ack_seal,
            pre_live_lineage_receipt=pre_live_lineage_receipt,
        )
    except BaseException:
        exact_lineage = False
    if not exact_lineage:
        return None
    full_live = type(live) is SequentialRunResponseConstructionConsumedLiveCustody
    full_cleanup_aliases = (
        full_live
        and type(cleanup) is SequentialRunResponseConstructionSessionCleanupCustody
        and live._session_tail_cleanup_backstop is cleanup
    )
    partial_full_cleanup_aliases = (
        full_live
        and cleanup is None
        and type(live._session_tail_cleanup_backstop)
        is SequentialRunResponseConstructionSessionCleanupCustody
    )
    settled_full_cleanup_aliases = (
        full_live
        and type(cleanup) is SequentialRunResponseConstructionSessionCleanupCustody
        and cleanup._terminal_projection is terminal
        and cleanup._settled
    )
    retained_full_cleanup_aliases = (
        full_live
        and type(cleanup) is SequentialRunResponseConstructionSessionCleanupCustody
        and cleanup._terminal_projection is terminal
    )
    if state in {"published_initialized", "claimed_initialized"}:
        if full_cleanup_aliases:
            return "initialized"
        return None
    if state == "published_cleanup_recovery_required":
        if type(aggregate) is not _SequentialResponseConstructionPreLiveRecoveryAggregate:
            return None
        record = aggregate._claim_record()
        if record.approved_destination is not retained_destination:
            return None
        return "cleanup_required"
    if state == "deposited" and full_cleanup_aliases:
        return "full_cleanup_publication_required"
    if state == "bound" and (full_cleanup_aliases or partial_full_cleanup_aliases):
        return "full_cleanup_deposit_required"
    if state == "bound" and live is None and cleanup is None and aggregate is None:
        return "pre_lifecycle"
    if state in {"bound", "deposited"}:
        if (
            type(aggregate) is not _SequentialResponseConstructionPreLiveRecoveryAggregate
            or live is not None
            or (
                cleanup is not None
                and type(cleanup)
                is not _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
            )
        ):
            return None
        aggregate._require_thread()
        if aggregate._state == "new" and state == "bound" and cleanup is None:
            return "pre_lifecycle"
        record = aggregate._claim_record()
        if record.approved_destination is not retained_destination or (
            cleanup is not None
            and (
                cleanup._approved_destination is not retained_destination
                or cleanup._commit_proof is not record.commit_proof
                or cleanup._handoff is not handoff
            )
        ):
            return None
        return "cleanup_recovery_required"
    if state not in {
        "published_cleanup_required",
        "claimed_cleanup_required",
        "cleanup_adopted",
        "terminal_projection_claimed",
    }:
        return None
    if retained_full_cleanup_aliases:
        if not settled_full_cleanup_aliases or _settled_terminal_phase_matches_handoff(
            state=state,
            terminal=terminal,
            terminal_result=terminal_result,
        ):
            return "cleanup_required"
        return None
    if (
        live is None
        and type(cleanup) is _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
    ):
        if cleanup._state == "settled":
            if (
                state in {"cleanup_adopted", "terminal_projection_claimed"}
                and cleanup._terminal_projection is terminal
                and _settled_terminal_phase_matches_handoff(
                    state=state,
                    terminal=terminal,
                    terminal_result=terminal_result,
                )
            ):
                return "cleanup_required"
            return None
        if cleanup._approved_destination is retained_destination and cleanup._handoff is handoff:
            return "cleanup_required"
    return None


def _retained_terminal_lineage_is_exact(
    *,
    handoff: object,
    retained_destination: object,
    state: str,
    challenge_id: object,
    live: object,
    cleanup: object,
    aggregate: object,
    terminal: object,
    handoff_terminal_result: object,
    transition: object,
    initialized_ack_seal: object,
    pre_live_lineage_receipt: object,
) -> bool:
    from .response_construction_session_cleanup import (
        SequentialRunResponseConstructionSessionCleanupCustody,
    )
    from .response_construction_session_failure_cleanup import (
        _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
    )
    from .response_construction_session_recovery import (
        _PreLiveSessionLineageReceipt,
        _PreLiveSessionRecoveryRecord,
        _SequentialResponseConstructionPreLiveRecoveryAggregate,
        _valid_commit_proof,
    )

    if (
        transition is not None
        and type(transition) is not LiveComputerChallengeOwnerTransitionCustody
    ):
        return False
    if terminal is None:
        return (
            state in {"approved_bound", "bound"}
            and live is None
            and cleanup is None
            and aggregate is None
            and type(initialized_ack_seal) is object
            and pre_live_lineage_receipt is None
            and handoff_terminal_result is None
        )
    if type(terminal) is not _SequentialResponseConstructionSessionTerminalProjectionCustody:
        return False
    terminal._require_thread()
    with terminal._lock:
        terminal._require_thread()
        terminal_phase = terminal._state
        terminal_identity = terminal._identity
        terminal_lineage_receipt = terminal._lineage_receipt
        terminal_result = terminal._result
    if not _terminal_phase_identity_result_is_exact(
        phase=terminal_phase,
        identity=terminal_identity,
        result=terminal_result,
    ):
        return False
    if terminal_identity is None:
        terminal_challenge_id = None
        terminal_invocation_id = None
        terminal_job_id = None
        terminal_run_id = None
        terminal_delegation_id = None
        terminal_memory_mode = None
    else:
        (
            terminal_challenge_id,
            terminal_invocation_id,
            terminal_job_id,
            terminal_run_id,
            terminal_delegation_id,
            terminal_memory_mode,
        ) = terminal_identity
    if state == "cleanup_adopted":
        if handoff_terminal_result is not None and not (
            terminal_phase == "projection_claimed" and handoff_terminal_result is terminal_result
        ):
            return False
    elif state == "terminal_projection_claimed":
        if (
            terminal_phase not in {"projection_claimed", "acknowledged"}
            or handoff_terminal_result is not terminal_result
        ):
            return False
    elif handoff_terminal_result is not None:
        return False
    if terminal_identity is not None and terminal_challenge_id != challenge_id:
        return False

    aggregate_phase = None
    if aggregate is not None:
        if (
            type(aggregate) is not _SequentialResponseConstructionPreLiveRecoveryAggregate
            or aggregate._handoff is not handoff
            or aggregate._terminal_projection is not terminal
        ):
            return False
        aggregate._require_thread()
        with aggregate._lock:
            aggregate._require_thread()
            aggregate_phase, record = aggregate._journal
        if aggregate_phase == "new" and record is None:
            if (
                terminal_phase != "candidate"
                or terminal_lineage_receipt is not None
                or pre_live_lineage_receipt is not None
            ):
                return False
        elif (
            aggregate_phase != "proof_deposited"
            or type(record) is not _PreLiveSessionRecoveryRecord
            or record.approved_destination is not retained_destination
            or record.terminal_projection is not terminal
            or record.transition is not transition
            or type(record.lineage_receipt) is not _PreLiveSessionLineageReceipt
            or (
                terminal_lineage_receipt is not None
                and terminal_lineage_receipt is not record.lineage_receipt
            )
            or (
                pre_live_lineage_receipt is not None
                and pre_live_lineage_receipt is not record.lineage_receipt
            )
            or not _valid_commit_proof(record.commit_proof)
        ):
            return False
        else:
            proof = record.commit_proof
            proof_challenge = proof[1]
            proof_job = proof[3]
            proof_run = proof[4]
            proof_delegation = proof[5]
            proof_binding = proof[7]
            if (
                proof_challenge.challenge_id != terminal_challenge_id
                or proof_challenge.payload["invocation_id"] != terminal_invocation_id
                or proof_job.id != terminal_job_id
                or proof_run.id != terminal_run_id
                or proof_delegation.delegation_id != terminal_delegation_id
                or proof_binding.payload["memory_mode"] != terminal_memory_mode
            ):
                return False

    full_live = type(live) is SequentialRunResponseConstructionConsumedLiveCustody
    full_cleanup = type(cleanup) is SequentialRunResponseConstructionSessionCleanupCustody
    pre_live_cleanup = (
        type(cleanup) is _SequentialRunResponseConstructionPreLiveSessionCleanupCustody
    )
    if live is not None and not full_live:
        return False
    if cleanup is not None and not (full_cleanup or pre_live_cleanup):
        return False
    if (full_cleanup and not full_live) or (full_live and pre_live_cleanup):
        return False
    root_settled = False
    if full_live:
        if pre_live_lineage_receipt is not None or terminal_lineage_receipt is not None:
            return False
        with live._lock:
            live_state = live._state
            live_identity = live._identity
            live_tail_cleanup = live._session_tail_cleanup_backstop
            live_ack_seal = live._session_initialization_ack_seal
        root_cleanup = cleanup if full_cleanup else live_tail_cleanup
        ack_seal_exact = initialized_ack_seal is not None and live_ack_seal is initialized_ack_seal
        ack_seal_publication_pending = (
            state == "bound" and initialized_ack_seal is not None and live_ack_seal is None
        )
        if (
            type(root_cleanup) is not SequentialRunResponseConstructionSessionCleanupCustody
            or root_cleanup._terminal_projection is not terminal
            or not (ack_seal_exact or ack_seal_publication_pending)
        ):
            return False
        exact_full_root, root_settled = _full_cleanup_lineage_is_exact(
            cleanup=root_cleanup,
            live=live,
            terminal=terminal,
            terminal_phase=terminal_phase,
            terminal_identity=terminal_identity,
            handoff_transition=transition,
            handoff_initialization_ack_seal=initialized_ack_seal,
            allow_initialization_ack_seal_pending=state == "bound",
        )
        if not exact_full_root:
            return False
        if (not root_settled and live_tail_cleanup is not root_cleanup) or (
            root_settled and live_tail_cleanup is not None
        ):
            return False
        if type(live_identity) is _SequentialRunResponseConstructionConsumedLiveIdentityFacts:
            if (
                live_identity.challenge_id != terminal_challenge_id
                or live_identity.invocation_id != terminal_invocation_id
                or live_identity.job_id != terminal_job_id
                or live_identity.run_id != terminal_run_id
                or live_identity.delegation_id != terminal_delegation_id
                or live_identity.memory_mode != terminal_memory_mode
            ):
                return False
        elif not (
            live_identity is None and live_state == "revoked" and terminal_result is not None
        ):
            return False
    elif type(initialized_ack_seal) is not object:
        return False

    if (
        not full_live
        and not pre_live_cleanup
        and aggregate is None
        and (terminal_lineage_receipt is not None or pre_live_lineage_receipt is not None)
    ):
        return False

    pre_live_cleanup_state = None
    if pre_live_cleanup:
        exact_pre_live_root, cleanup_state = _pre_live_cleanup_lineage_is_exact(
            cleanup=cleanup,
            retained_destination=retained_destination,
            handoff=handoff,
            terminal=terminal,
            terminal_identity=terminal_identity,
            terminal_result=terminal_result,
            handoff_transition=transition,
            handoff_lineage_receipt=pre_live_lineage_receipt,
            handoff_challenge_id=challenge_id,
        )
        if not exact_pre_live_root:
            return False
        pre_live_cleanup_state = cleanup_state
    return _terminal_phase_matches_retained_state(
        state=state,
        terminal_phase=terminal_phase,
        aggregate_phase=aggregate_phase,
        full_live=full_live,
        full_cleanup_settled=root_settled,
        pre_live_cleanup_state=pre_live_cleanup_state,
    )


def _terminal_phase_identity_result_is_exact(
    *,
    phase: str,
    identity: object,
    result: object,
) -> bool:
    from branespace.kernel.domain.agents.sequential_command_results import (
        AgentRunSequentialObservationLaneState,
    )
    from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
        AgentRunSequentialResponseConstructionCommandResult,
    )

    full_identity = (
        type(identity) is tuple
        and len(identity) == 6
        and all(type(value) is str and value for value in identity)
        and identity[5] in {"disabled", "bound"}
    )
    if phase in {"candidate", "commit_unknown", "committed"}:
        return result is None and full_identity
    if phase in {"initialized", "abandoned"}:
        return result is None and identity is None
    if (
        phase not in {"cleanup_settled", "projection_claimed", "acknowledged"}
        or type(result) is not AgentRunSequentialResponseConstructionCommandResult
    ):
        return False
    if phase == "acknowledged" or not result.lifecycle_present:
        return identity is None
    if result.observation_lane_state is AgentRunSequentialObservationLaneState.DISABLED:
        memory_mode = "disabled"
    elif result.observation_lane_state is AgentRunSequentialObservationLaneState.NOT_RECORDED:
        memory_mode = "bound"
    else:
        return False
    return identity == (
        result.challenge_id,
        result.invocation_id,
        result.job_id,
        result.run_id,
        result.delegation_id,
        memory_mode,
    )


def _terminal_phase_matches_retained_state(
    *,
    state: str,
    terminal_phase: str,
    aggregate_phase: str | None,
    full_live: bool,
    full_cleanup_settled: bool,
    pre_live_cleanup_state: str | None,
) -> bool:
    if state == "bound":
        if full_live:
            return terminal_phase == "committed"
        if pre_live_cleanup_state is not None:
            return terminal_phase in {"commit_unknown", "committed"}
        if aggregate_phase == "new":
            return terminal_phase == "candidate"
        if aggregate_phase == "proof_deposited":
            return terminal_phase in {"candidate", "commit_unknown", "committed"}
        return terminal_phase == "candidate"
    if state == "deposited":
        if full_live:
            return terminal_phase == "committed"
        if pre_live_cleanup_state is not None:
            return terminal_phase in {"commit_unknown", "committed"}
        return False
    if state in {"published_initialized", "claimed_initialized"}:
        return full_live and terminal_phase == "committed"
    if state == "published_cleanup_recovery_required":
        return aggregate_phase == "proof_deposited" and terminal_phase in {
            "commit_unknown",
            "committed",
        }
    if state in {"published_cleanup_required", "claimed_cleanup_required"}:
        if full_live and not full_cleanup_settled:
            return terminal_phase == "committed"
        if pre_live_cleanup_state is not None and pre_live_cleanup_state != "settled":
            return terminal_phase in {"commit_unknown", "committed"}
        return False
    if state == "cleanup_adopted":
        if terminal_phase in {"cleanup_settled", "projection_claimed"}:
            return True
        if full_live and not full_cleanup_settled:
            return terminal_phase == "committed"
        if pre_live_cleanup_state is not None and pre_live_cleanup_state != "settled":
            return terminal_phase in {"commit_unknown", "committed"}
        return False
    if state == "terminal_projection_claimed":
        return terminal_phase in {"projection_claimed", "acknowledged"}
    return False


def _settled_terminal_phase_matches_handoff(
    *,
    state: str,
    terminal: object,
    terminal_result: object,
) -> bool:
    if type(terminal) is not _SequentialResponseConstructionSessionTerminalProjectionCustody:
        return False
    terminal._require_thread()
    with terminal._lock:
        terminal._require_thread()
        phase = terminal._state
        result = terminal._result
    if state == "cleanup_adopted":
        return (terminal_result is None and phase == "cleanup_settled") or (
            phase == "projection_claimed" and (terminal_result is None or terminal_result is result)
        )
    if state == "terminal_projection_claimed":
        return (
            terminal_result is not None
            and terminal_result is result
            and phase in {"projection_claimed", "acknowledged"}
        )
    return False


def _recover_prior_session_initialization_publication_state(
    handoff: object,
    *,
    destination: object | None,
) -> str | None:
    state = _authoritative_session_initialization_publication_state(
        handoff,
        destination=destination,
    )
    if state == "pre_lifecycle":
        return "unavailable"
    if state != "cleanup_recovery_required":
        if state not in {
            "full_cleanup_deposit_required",
            "full_cleanup_publication_required",
        }:
            return state
        if state == "full_cleanup_deposit_required":
            handoff._require_thread()  # type: ignore[attr-defined]
            with handoff._lock:  # type: ignore[attr-defined]
                live = handoff._live  # type: ignore[attr-defined]
                cleanup = handoff._cleanup  # type: ignore[attr-defined]
            if type(live) is not SequentialRunResponseConstructionConsumedLiveCustody:
                return "outcome_unknown"
            if cleanup is None:
                cleanup = live._session_tail_cleanup_backstop
            with suppress(BaseException):
                handoff._deposit(live=live, cleanup=cleanup)  # type: ignore[attr-defined]
        with suppress(BaseException):
            handoff._publish_cleanup_required()  # type: ignore[attr-defined]
        recovered = _authoritative_session_initialization_publication_state(
            handoff,
            destination=destination,
        )
        return recovered if recovered == "cleanup_required" else "outcome_unknown"
    from .response_construction_session_failure_cleanup import (
        _published_or_recoverable_pre_live_cleanup,
    )

    if _published_or_recoverable_pre_live_cleanup(handoff):
        return "cleanup_required"
    return "outcome_unknown"


def _detach_initialized_handoff_currentness_delegate(
    *,
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
    live: SequentialRunResponseConstructionConsumedLiveCustody,
) -> None:
    with currentness._lock:
        delegate = currentness._transferred_cleanup_delegate
        if currentness._state != "transferred" or (delegate is not live and delegate is not None):
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        if delegate is live:
            currentness._transferred_cleanup_delegate = None


__all__: tuple[str, ...] = ()
