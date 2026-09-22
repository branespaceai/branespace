"""Persistence contract for the one supported computer-delegation policy."""

from typing import Protocol

from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicy,
    ComputerDelegationPolicySnapshot,
)


class ComputerDelegationPolicyStore(Protocol):
    def inspect(self) -> ComputerDelegationPolicySnapshot: ...

    def replace_policy(
        self, *, expected_revision: int | None, policy: ComputerDelegationPolicy
    ) -> ComputerDelegationPolicySnapshot: ...
