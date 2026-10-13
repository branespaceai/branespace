"""Persistence contract for the one supported computer-delegation policy."""

from typing import Protocol

from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicy,
    ComputerDelegationPolicySnapshot,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ComputerDelegationPolicyStore(Protocol):
    def initialize(self, *, scope: TransactionScope) -> None:
        """Validate startup custody, applying supported canonical conversion atomically.

        Preserve existing destinations and historical facts. If conversion is
        needed, unsupported or corrupt legacy custody must not become a default.
        """
        ...

    def inspect(self) -> ComputerDelegationPolicySnapshot: ...

    def replace_policy(
        self,
        *,
        expected_revision: int | None,
        policy: ComputerDelegationPolicy,
        scope: TransactionScope | None = None,
    ) -> ComputerDelegationPolicySnapshot: ...
