"""Durable-state classifier for a parked ADR-123 operation presenter."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalPacket,
    SequentialComputerOperationApprovalState,
    validate_sequential_computer_operation_approval_packet_record,
)


class _DecisionKind(StrEnum):
    PREPARED = "prepared"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True)
class _DecisionOutcome:
    kind: _DecisionKind
    approval: SequentialComputerOperationApproval | None


def _classify_existing_decision(
    *,
    current: SequentialComputerOperationApproval | None,
    current_delegation: SequentialRunDelegation | None,
    expected_delegation: SequentialRunDelegation,
    packet: SequentialComputerOperationApprovalPacket,
) -> _DecisionOutcome:
    if current is None:
        return _DecisionOutcome(_DecisionKind.OUTCOME_UNKNOWN, None)
    try:
        validate_sequential_computer_operation_approval_packet_record(
            current,
            packet=packet,
        )
    except Exception:
        return _DecisionOutcome(_DecisionKind.OUTCOME_UNKNOWN, current)
    if current.state is SequentialComputerOperationApprovalState.EXPIRED:
        return _DecisionOutcome(_DecisionKind.EXPIRED, current)
    if current.state is SequentialComputerOperationApprovalState.INVALIDATED:
        if (
            current.invalidation_code
            is SequentialComputerOperationApprovalInvalidationCode.RUN_CANCELLED
        ):
            return _DecisionOutcome(
                (
                    _DecisionKind.CANCELLED
                    if _is_exact_cancellation_successor(
                        current_delegation,
                        expected=expected_delegation,
                    )
                    else _DecisionKind.OUTCOME_UNKNOWN
                ),
                current,
            )
        if (
            current.invalidation_code
            is SequentialComputerOperationApprovalInvalidationCode.PRESENTER_DENIED
        ):
            return _DecisionOutcome(_DecisionKind.DENIED, current)
        return _DecisionOutcome(_DecisionKind.UNAVAILABLE, current)
    if current_delegation != expected_delegation:
        return _DecisionOutcome(_DecisionKind.UNAVAILABLE, current)
    if current.state is SequentialComputerOperationApprovalState.APPROVED:
        return _DecisionOutcome(_DecisionKind.APPROVED, current)
    if current.state is SequentialComputerOperationApprovalState.PREPARED:
        return _DecisionOutcome(_DecisionKind.PREPARED, current)
    return _DecisionOutcome(_DecisionKind.OUTCOME_UNKNOWN, current)


def _is_exact_cancellation_successor(
    current: SequentialRunDelegation | None,
    *,
    expected: SequentialRunDelegation,
) -> bool:
    if type(current) is not SequentialRunDelegation:
        return False
    try:
        return current == revoke_sequential_run_delegation(
            expected,
            transitioned_at=current.state_changed_at,
        )
    except Exception:
        return False


__all__ = ()
