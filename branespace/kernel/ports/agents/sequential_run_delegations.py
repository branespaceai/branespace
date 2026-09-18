"""Persistence port for sequential agent Run delegations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.ports.substrate.transactions import TransactionScope


class SequentialRunDelegationPersistenceError(RuntimeError):
    """Raised when durable delegation state cannot be proven exact."""


class SequentialRunDelegationCompareAndSetError(SequentialRunDelegationPersistenceError):
    """Raised when an exact delegation revision/state CAS loses."""


@dataclass(frozen=True, slots=True)
class SequentialRunMovePrefixSummary:
    """O(1) SQLite-maintained structural summary for one sequential Move prefix."""

    delegation_id: str
    run_id: str
    move_count: int
    last_move_id: str | None
    last_move_state: MoveState | None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.delegation_id, str)
            or not self.delegation_id
            or not isinstance(self.run_id, str)
            or not self.run_id
            or type(self.move_count) is not int
            or self.move_count < 0
        ):
            raise ValueError("sequential Move prefix summary identity is invalid.")
        if self.move_count == 0:
            if self.last_move_id is not None or self.last_move_state is not None:
                raise ValueError("empty sequential Move prefix summary is invalid.")
        elif (
            not isinstance(self.last_move_id, str)
            or not self.last_move_id
            or not isinstance(self.last_move_state, MoveState)
        ):
            raise ValueError("nonempty sequential Move prefix summary is invalid.")


class SequentialRunDelegationStore(Protocol):
    def create(
        self,
        *,
        scope: TransactionScope,
        delegation: SequentialRunDelegation,
    ) -> SequentialRunDelegation: ...

    def get_move_prefix(self, run_id: str) -> SequentialRunMovePrefixSummary | None: ...

    def get(self, delegation_id: str) -> SequentialRunDelegation | None: ...

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected_revision: int,
        expected_state: SequentialRunDelegationState,
        replacement: SequentialRunDelegation,
    ) -> SequentialRunDelegation: ...
