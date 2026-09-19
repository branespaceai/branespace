"""Delegation revision grammar for ADR-123 aggregate terminalization."""

from __future__ import annotations

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)


def final_sequential_delegation_revision_is_consistent(
    delegation: SequentialRunDelegation,
    *,
    completed_computer_count: int,
) -> bool:
    """Return whether the final revision has one legal ADR-123 history.

    Every completed computer operation contributes reservation T1 plus known
    T2 clearance. Admission-only expiry and later revocation may each add one
    transition, and aggregate closure adds the final revision.
    """

    if (
        type(completed_computer_count) is not int
        or completed_computer_count < 0
        or delegation.allowance_reserved != completed_computer_count
        or delegation.next_allowance_ordinal != completed_computer_count + 1
    ):
        return False
    base_revision = 1 + (2 * completed_computer_count)
    allowance_remaining = completed_computer_count < delegation.scope.allowance_total
    if delegation.state is SequentialRunDelegationState.ACTIVE:
        expected = {base_revision} if allowance_remaining else set()
    elif delegation.state is SequentialRunDelegationState.EXHAUSTED:
        expected = {base_revision} if not allowance_remaining else set()
    elif delegation.state is SequentialRunDelegationState.EXPIRED:
        expected = {base_revision + 1} if allowance_remaining else set()
    elif delegation.state is SequentialRunDelegationState.REVOKED:
        expected = {base_revision + 1}
        if allowance_remaining:
            expected.add(base_revision + 2)
    elif delegation.state is SequentialRunDelegationState.CLOSED:
        if delegation.terminal_reason is SequentialRunDelegationTerminalReason.RUN_CANCELLED:
            expected = {base_revision + 2}
            if allowance_remaining:
                expected.add(base_revision + 3)
        elif delegation.terminal_reason in {
            SequentialRunDelegationTerminalReason.RUN_COMPLETED,
            SequentialRunDelegationTerminalReason.RUN_FAILED,
        }:
            expected = {base_revision + 1}
            if allowance_remaining:
                expected.add(base_revision + 2)
        else:
            expected = set()
    else:
        expected = set()
    return delegation.revision in expected


def inspection_sequential_delegation_revision_is_consistent(
    delegation: SequentialRunDelegation,
    *,
    completed_computer_count: int,
    running_computer_count: int,
    active_computer_operation_id: str | None,
) -> bool:
    """Validate allowance and revision state against a coherent Move prefix."""

    if (
        type(completed_computer_count) is not int
        or completed_computer_count < 0
        or type(running_computer_count) is not int
        or running_computer_count not in {0, 1}
        or (active_computer_operation_id is None) != (running_computer_count == 0)
    ):
        return False
    admitted_count = completed_computer_count + running_computer_count
    if (
        delegation.allowance_reserved != admitted_count
        or delegation.next_allowance_ordinal != admitted_count + 1
        or delegation.active_operation_id != active_computer_operation_id
    ):
        return False
    if not running_computer_count:
        return final_sequential_delegation_revision_is_consistent(
            delegation,
            completed_computer_count=completed_computer_count,
        )

    base_revision = 1 + (2 * completed_computer_count)
    allowance_remaining = admitted_count < delegation.scope.allowance_total
    if delegation.state is SequentialRunDelegationState.ACTIVE:
        expected = {base_revision + 1} if allowance_remaining else set()
    elif delegation.state is SequentialRunDelegationState.EXHAUSTED:
        expected = {base_revision + 1} if not allowance_remaining else set()
    elif delegation.state is SequentialRunDelegationState.EXPIRED:
        expected = {base_revision + 2} if allowance_remaining else set()
    elif delegation.state is SequentialRunDelegationState.REVOKED:
        expected = {base_revision + 2}
        if allowance_remaining:
            expected.add(base_revision + 3)
    elif delegation.state is SequentialRunDelegationState.QUARANTINED:
        expected = {base_revision + 2, base_revision + 3}
        if allowance_remaining:
            expected.add(base_revision + 4)
    else:
        expected = set()
    return delegation.revision in expected
