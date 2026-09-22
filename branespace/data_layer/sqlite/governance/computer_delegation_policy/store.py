"""Event-backed policy custody shared by inspection and transactional admission."""

from branespace.data_layer.sqlite.substrate.settings.canonical_setting import (
    CanonicalSettingRevisionConflict,
    EventBackedSettingStore,
)
from branespace.data_layer.sqlite.substrate.settings.legacy_agent_run_defaults import (
    require_no_legacy_agent_run_defaults,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicy,
    ComputerDelegationPolicyRevisionConflict,
    ComputerDelegationPolicySnapshot,
    computer_delegation_policy_from_value,
)

COMPUTER_DELEGATION_POLICY_COORDINATE = {
    "scope_type": "capability_policy",
    "scope_id": "computer.execute",
    "key": "run_delegated.v1",
}


def _snapshot(setting, revision):
    return ComputerDelegationPolicySnapshot(
        revision,
        ComputerDelegationPolicy()
        if setting is None
        else computer_delegation_policy_from_value(setting.value),
    )


class SQLiteComputerDelegationPolicyStore(EventBackedSettingStore):
    def __init__(self, database):
        super().__init__(database, coordinate=COMPUTER_DELEGATION_POLICY_COORDINATE)

    def inspect(self) -> ComputerDelegationPolicySnapshot:
        setting, revision = self.get_current()
        if setting is None:
            require_no_legacy_agent_run_defaults(self._db)
        return _snapshot(setting, revision)

    def replace_policy(self, *, expected_revision, policy) -> ComputerDelegationPolicySnapshot:
        if type(policy) is not ComputerDelegationPolicy:
            raise ValueError("computer_delegation_policy_invalid")
        try:
            with SQLiteUnitOfWork(self._db).transaction():
                self.inspect()
                return _snapshot(
                    *self.replace_in_transaction(
                        expected_revision=expected_revision,
                        value=policy.value(),
                        require_valid_current=computer_delegation_policy_from_value,
                    )
                )
        except CanonicalSettingRevisionConflict:
            raise ComputerDelegationPolicyRevisionConflict(
                "computer_delegation_policy_revision_conflict"
            ) from None


def read_computer_delegation_policy(connection) -> ComputerDelegationPolicySnapshot:
    """Read in the caller's transaction when one already protects admission."""
    return SQLiteComputerDelegationPolicyStore(connection).inspect()
