"""Computer-specific coherent-read checks for sequential Run inspection."""

from __future__ import annotations

import sqlite3

from branespace.data_layer.sqlite.computer_executions.evidence import (
    list_shared_quarantining_physical_resource_lock_ids,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalState,
)
from branespace.kernel.domain.extensions.runtime import Job, Run
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionPersistenceError,
)


def sequential_resource_is_quarantined(
    connection: sqlite3.Connection,
    *,
    physical_lock_id: str,
) -> bool:
    """Read exhaustive shared quarantine truth in the caller's snapshot."""

    try:
        quarantining_lock_ids = list_shared_quarantining_physical_resource_lock_ids(connection)
    except (ComputerExecutionPersistenceError, sqlite3.Error) as exc:
        raise ValueError("computer resource quarantine evidence is invalid.") from exc
    return physical_lock_id in quarantining_lock_ids


def pending_computer_approval_matches_root(
    approval: SequentialComputerOperationApproval,
    *,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
    next_callback_ordinal: int,
) -> bool:
    if (
        type(approval) is not SequentialComputerOperationApproval
        or approval.state
        not in {
            SequentialComputerOperationApprovalState.PREPARED,
            SequentialComputerOperationApprovalState.APPROVED,
        }
        or type(next_callback_ordinal) is not int
        or next_callback_ordinal < 1
    ):
        return False
    payload = approval.payload
    scope = delegation.scope.payload
    return (
        payload["invocation_id"] == scope["invocation_id"]
        and payload["job_id"] == job.id
        and payload["run_id"] == run.id
        and payload["delegation_id"] == delegation.delegation_id
        and payload["expected_delegation_revision"] == delegation.revision
        and payload["callback_ordinal"] == next_callback_ordinal
        and payload["prospective_allowance_ordinal"] == delegation.next_allowance_ordinal
        and delegation.state is SequentialRunDelegationState.ACTIVE
        and delegation.active_operation_id is None
    )
