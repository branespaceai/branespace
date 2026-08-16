"""Exact retained-lineage checks for selected-v2 session cleanup recovery."""

from __future__ import annotations

from branespace.app.services.agent_runs.sequential.response_construction_consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.computer_executions.live_challenge_owners import (
    LiveComputerChallengeOwnerTransitionCustody,
)


def _full_cleanup_lineage_is_exact(
    *,
    cleanup: object,
    live: object,
    terminal: object,
    terminal_phase: object,
    terminal_identity: object,
    handoff_transition: object,
    handoff_initialization_ack_seal: object,
    allow_initialization_ack_seal_pending: bool,
) -> tuple[bool, bool]:
    from .response_construction_session_cleanup import (
        SequentialRunResponseConstructionSessionCleanupCustody,
    )

    if (
        type(cleanup) is not SequentialRunResponseConstructionSessionCleanupCustody
        or type(live) is not SequentialRunResponseConstructionConsumedLiveCustody
    ):
        return (False, False)
    cleanup._require_thread()
    with cleanup._lock:
        cleanup._require_thread()
        settled = cleanup._settled
        direct = (
            cleanup._app_home,
            cleanup._authority_scope,
            cleanup._physical_resource_lock_id,
            cleanup._challenge_id,
            cleanup._currentness,
            cleanup._live,
            cleanup._terminal_projection,
            cleanup._transition,
        )
        registry_owned = cleanup._registry_owned
        direct_ack_seal = cleanup._initialization_ack_seal
        lineage = cleanup._lineage
    active = type(lineage) is tuple and len(lineage) == 10 and lineage[0] == "active"
    receipt = type(lineage) is tuple and len(lineage) == 4 and lineage[0] == "settled"
    if active:
        retained = lineage[1:]
        original_transition = retained[7]
        retained_ack_seal = retained[8]
        if (
            type(retained[4]) is not SequentialRunResponseConstructionInitialCurrentnessCustody
            or retained[5] is not live
            or retained[6] is not terminal
        ):
            return (False, settled)
    elif receipt:
        retained = None
        original_transition = lineage[2]
        retained_ack_seal = lineage[3]
        if lineage[1] is not terminal:
            return (False, settled)
    else:
        return (False, settled)
    if type(handoff_initialization_ack_seal) is not object or not (
        direct_ack_seal is handoff_initialization_ack_seal
        and retained_ack_seal is handoff_initialization_ack_seal
        or allow_initialization_ack_seal_pending
        and direct_ack_seal is None
        and retained_ack_seal is None
    ):
        return (False, settled)
    if not _transition_lineage_is_exact(
        original=original_transition,
        direct=direct[7],
        handoff=handoff_transition,
        settled=settled,
    ):
        return (False, settled)
    terminalized_pending = (
        not settled
        and active
        and terminal_phase == "cleanup_settled"
        and direct[:4] == retained[:4]
        and direct[4:7] == (None, None, terminal)
        and (direct[7] is None or direct[7] is original_transition)
        and not registry_owned
        and direct_ack_seal is handoff_initialization_ack_seal
    )
    if terminalized_pending:
        currentness = retained[4]
        with currentness._lock:
            currentness_terminal = (
                currentness._state == "revoked"
                and currentness._transferred_cleanup_delegate is None
            )
        return (currentness_terminal, True)
    if not settled:
        if (
            not active
            or not all(
                value is exact for value, exact in zip(direct[:7], retained[:7], strict=True)
            )
            or type(registry_owned) is not bool
        ):
            return (False, settled)
        if type(terminal_identity) is not tuple or direct[3] != terminal_identity[0]:
            return (False, settled)
        return (True, settled)
    if registry_owned:
        return (False, settled)
    if receipt:
        return (
            direct == (None, None, None, None, None, None, terminal, None),
            settled,
        )
    if not all(
        value is None or value is exact
        for value, exact in zip(direct[:6], retained[:6], strict=True)
    ):
        return (False, settled)
    return (
        direct[6] is terminal and (direct[7] is None or direct[7] is original_transition),
        settled,
    )


def _scrub_settled_full_cleanup_aliases(cleanup: object) -> None:
    from .response_construction_session_cleanup import (
        _CLEANUP_UNAVAILABLE,
        SequentialRunResponseConstructionSessionCleanupCustody,
    )

    if type(cleanup) is not SequentialRunResponseConstructionSessionCleanupCustody:
        raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
    cleanup._require_thread()
    with cleanup._lock:
        cleanup._require_thread()
        if not cleanup._settled or cleanup._completed_for_initialized_handoff:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        lineage = cleanup._lineage
        if type(lineage) is not tuple or not lineage:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        if lineage[0] == "active" and len(lineage) == 10:
            terminal = lineage[7]
            transition = lineage[8]
            initialization_ack_seal = lineage[9]
        elif lineage[0] == "settled" and len(lineage) == 4:
            terminal = lineage[1]
            transition = lineage[2]
            initialization_ack_seal = lineage[3]
        else:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        if terminal is not cleanup._terminal_projection:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        if initialization_ack_seal is not cleanup._initialization_ack_seal:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        cleanup._live = None
        cleanup._currentness = None
        cleanup._transition = None
        cleanup._registry_owned = False
        cleanup._clear_identity()
        cleanup._lineage = (
            "settled",
            terminal,
            transition,
            initialization_ack_seal,
        )


def _bind_full_cleanup_initialization_ack_seal(
    cleanup: object,
    *,
    seal: object,
) -> None:
    from .response_construction_session_cleanup import (
        _CLEANUP_UNAVAILABLE,
        SequentialRunResponseConstructionSessionCleanupCustody,
    )

    if (
        type(cleanup) is not SequentialRunResponseConstructionSessionCleanupCustody
        or type(seal) is not object
    ):
        raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
    cleanup._require_thread()
    with cleanup._lock:
        cleanup._require_thread()
        lineage = cleanup._lineage
        if (
            cleanup._settled
            or type(lineage) is not tuple
            or len(lineage) != 10
            or lineage[0] != "active"
            or (
                cleanup._initialization_ack_seal is not None
                and cleanup._initialization_ack_seal is not seal
            )
            or (lineage[9] is not None and lineage[9] is not seal)
        ):
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        cleanup._initialization_ack_seal = seal
        cleanup._lineage = (*lineage[:9], seal)


def _pre_live_cleanup_lineage_is_exact(
    *,
    cleanup: object,
    retained_destination: object,
    handoff: object,
    terminal: object,
    terminal_identity: object,
    terminal_result: object,
    handoff_transition: object,
    handoff_lineage_receipt: object,
    handoff_challenge_id: object,
) -> tuple[bool, str | None]:
    from .response_construction_session_failure_cleanup import (
        _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
    )
    from .response_construction_session_recovery import _PreLiveSessionLineageReceipt

    if type(cleanup) is not _SequentialRunResponseConstructionPreLiveSessionCleanupCustody:
        return (False, None)
    cleanup._require_thread()
    with cleanup._lock:
        cleanup._require_thread()
        state = cleanup._state
        direct = (
            cleanup._approved_destination,
            cleanup._commit_proof,
            cleanup._currentness,
            cleanup._handoff,
            cleanup._terminal_projection,
            cleanup._transition,
        )
        direct_lineage_receipt = cleanup._lineage_receipt
        lineage = cleanup._lineage
    active = type(lineage) is tuple and len(lineage) == 8 and lineage[0] == "active"
    receipt = type(lineage) is tuple and len(lineage) == 4 and lineage[0] == "settled"
    if active:
        retained = lineage[1:]
        original_transition = retained[5]
        lineage_receipt = retained[6]
        if (
            retained[0] is not retained_destination
            or type(retained[2]) is not SequentialRunResponseConstructionInitialCurrentnessCustody
            or retained[3] is not handoff
            or retained[4] is not terminal
            or type(lineage_receipt) is not _PreLiveSessionLineageReceipt
            or direct_lineage_receipt is not lineage_receipt
            or lineage_receipt is not handoff_lineage_receipt
            or terminal._lineage_receipt is not lineage_receipt
            or lineage_receipt.identity != _commit_proof_identity(retained[1])
            or not _commit_proof_matches_terminal_identity(
                retained[1],
                terminal_identity=terminal_identity,
            )
        ):
            return (False, state)
    elif receipt:
        retained = None
        original_transition = lineage[2]
        lineage_receipt = lineage[3]
        if (
            lineage[1] is not terminal
            or type(lineage_receipt) is not _PreLiveSessionLineageReceipt
            or direct_lineage_receipt is not lineage_receipt
            or lineage_receipt is not handoff_lineage_receipt
            or terminal._lineage_receipt is not lineage_receipt
        ):
            return (False, state)
    else:
        return (False, state)
    if not _lineage_receipt_matches_terminal(
        lineage_receipt,
        handoff_challenge_id=handoff_challenge_id,
        terminal_identity=terminal_identity,
        terminal_result=terminal_result,
    ):
        return (False, state)
    settled = state == "settled"
    if not _transition_lineage_is_exact(
        original=original_transition,
        direct=direct[5],
        handoff=handoff_transition,
        settled=settled,
    ):
        return (False, state)
    if not settled:
        return (
            active
            and all(value is exact for value, exact in zip(direct[:5], retained[:5], strict=True)),
            state,
        )
    if receipt:
        return (direct == (None, None, None, None, terminal, None), state)
    return (
        direct[4] is terminal
        and all(
            value is None or value is exact
            for value, exact in zip(direct[:4], retained[:4], strict=True)
        )
        and (direct[5] is None or direct[5] is original_transition),
        state,
    )


def _require_active_pre_live_cleanup_lineage(cleanup: object) -> None:
    from .response_construction_session_failure_cleanup import (
        _FAILURE_CLEANUP_UNAVAILABLE,
        _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
    )

    if type(cleanup) is not _SequentialRunResponseConstructionPreLiveSessionCleanupCustody:
        raise RuntimeError(_FAILURE_CLEANUP_UNAVAILABLE) from None
    cleanup._require_thread()
    with cleanup._lock:
        cleanup._require_thread()
        destination = cleanup._approved_destination
        handoff = cleanup._handoff
        terminal = cleanup._terminal_projection
    handoff._require_thread()
    with handoff._lock:
        handoff._require_thread()
        transition = handoff._transition
        handoff_lineage_receipt = handoff._pre_live_lineage_receipt
        handoff_challenge_id = handoff._challenge_id
    terminal._require_thread()
    with terminal._lock:
        terminal._require_thread()
        terminal_identity = terminal._identity
        terminal_result = terminal._result
    valid, state = _pre_live_cleanup_lineage_is_exact(
        cleanup=cleanup,
        retained_destination=destination,
        handoff=handoff,
        terminal=terminal,
        terminal_identity=terminal_identity,
        terminal_result=terminal_result,
        handoff_transition=transition,
        handoff_lineage_receipt=handoff_lineage_receipt,
        handoff_challenge_id=handoff_challenge_id,
    )
    if not valid or state == "settled":
        raise RuntimeError(_FAILURE_CLEANUP_UNAVAILABLE) from None


def _transition_lineage_is_exact(
    *,
    original: object,
    direct: object,
    handoff: object,
    settled: bool,
) -> bool:
    if original is None:
        return direct is None and handoff is None
    if (
        type(original) is not LiveComputerChallengeOwnerTransitionCustody
        or handoff is not original
        or (direct is not original and direct is not None)
    ):
        return False
    if settled:
        return original._released
    return direct is original or original._released


def _commit_proof_matches_terminal_identity(
    proof: object,
    *,
    terminal_identity: object,
) -> bool:
    from .response_construction_session_recovery import _valid_commit_proof

    if not _valid_commit_proof(proof):
        return False
    if terminal_identity is None:
        return True
    if type(terminal_identity) is not tuple or len(terminal_identity) != 6:
        return False
    return terminal_identity == _commit_proof_identity(proof)


def _commit_proof_identity(proof: tuple[object, ...]) -> tuple[str, ...]:
    challenge = proof[1]
    return (
        challenge.challenge_id,
        challenge.payload["invocation_id"],
        proof[3].id,
        proof[4].id,
        proof[5].delegation_id,
        proof[7].payload["memory_mode"],
    )


def _lineage_receipt_matches_terminal(
    receipt: object,
    *,
    handoff_challenge_id: object,
    terminal_identity: object,
    terminal_result: object,
) -> bool:
    from branespace.kernel.domain.agents.sequential_command_results import (
        AgentRunSequentialObservationLaneState,
    )
    from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
        AgentRunSequentialResponseConstructionCommandResult,
    )

    from .response_construction_session_recovery import _PreLiveSessionLineageReceipt

    if (
        type(receipt) is not _PreLiveSessionLineageReceipt
        or receipt.identity[0] != handoff_challenge_id
    ):
        return False
    if terminal_identity is not None:
        return receipt.identity == terminal_identity
    if (
        type(terminal_result) is AgentRunSequentialResponseConstructionCommandResult
        and terminal_result.lifecycle_present
    ):
        if (
            terminal_result.observation_lane_state
            is AgentRunSequentialObservationLaneState.DISABLED
        ):
            memory_mode = "disabled"
        elif (
            terminal_result.observation_lane_state
            is AgentRunSequentialObservationLaneState.NOT_RECORDED
        ):
            memory_mode = "bound"
        else:
            return False
        return receipt.identity == (
            terminal_result.challenge_id,
            terminal_result.invocation_id,
            terminal_result.job_id,
            terminal_result.run_id,
            terminal_result.delegation_id,
            memory_mode,
        )
    return True


__all__: tuple[str, ...] = ()
