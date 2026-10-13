"""Typed policy inspection and replacement; never engine configuration."""

from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicySnapshot,
    computer_delegation_policy_from_value,
    validate_policy_revision,
)
from branespace.kernel.ports.governance.computer_delegation_policy import (
    ComputerDelegationPolicyStore,
)


class ComputerDelegationPolicyService:
    def __init__(self, store: ComputerDelegationPolicyStore):
        self._store = store

    def inspect(self) -> ComputerDelegationPolicySnapshot:
        return self._store.inspect()

    def replace(self, *, expected_revision, policy, scope=None) -> ComputerDelegationPolicySnapshot:
        validate_policy_revision(expected_revision)
        return self._store.replace_policy(
            expected_revision=expected_revision,
            scope=scope,
            policy=computer_delegation_policy_from_value(policy),
        )
