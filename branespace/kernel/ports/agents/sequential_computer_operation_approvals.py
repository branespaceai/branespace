"""Persistence port for ADR-123 per-operation computer approval state."""

from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class SequentialComputerOperationApprovalPersistenceError(RuntimeError):
    """Raised when durable T0 approval state cannot be proven exact."""


class SequentialComputerOperationApprovalCompareAndSetError(
    SequentialComputerOperationApprovalPersistenceError
):
    """Raised when an exact approval-state CAS loses."""


class SequentialComputerOperationApprovalActiveError(
    SequentialComputerOperationApprovalPersistenceError
):
    """Raised when a Run already owns one prepared or approved record."""


class SequentialComputerOperationApprovalReader(Protocol):
    def get_by_id(
        self,
        approval_id: str,
    ) -> SequentialComputerOperationApproval | None: ...

    def get_nonterminal_for_run(
        self,
        run_id: str,
    ) -> SequentialComputerOperationApproval | None: ...


class SequentialComputerOperationApprovalStore(SequentialComputerOperationApprovalReader, Protocol):
    def create_prepared(
        self,
        *,
        scope: TransactionScope,
        approval: SequentialComputerOperationApproval,
    ) -> SequentialComputerOperationApproval: ...

    def access_by_id(
        self,
        *,
        scope: TransactionScope,
        approval_id: str,
        observed_at: str,
    ) -> SequentialComputerOperationApproval | None: ...

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: SequentialComputerOperationApproval,
        replacement: SequentialComputerOperationApproval,
    ) -> SequentialComputerOperationApproval: ...

    def consume_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        expected: SequentialComputerOperationApproval,
        transitioned_at: str,
    ) -> SequentialComputerOperationApproval: ...

    def invalidate_for_cancellation_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        run_id: str,
        transitioned_at: str,
    ) -> SequentialComputerOperationApproval | None: ...
