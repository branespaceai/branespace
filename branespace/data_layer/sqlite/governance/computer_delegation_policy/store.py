"""Event-backed policy custody shared by inspection and transactional admission."""

from contextlib import nullcontext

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
    def __init__(self, database, *, transactions=None):
        super().__init__(
            database, coordinate=COMPUTER_DELEGATION_POLICY_COORDINATE, transactions=transactions
        )

    def inspect(self) -> ComputerDelegationPolicySnapshot:
        setting, revision = self.get_current()
        if setting is None:
            require_no_legacy_agent_run_defaults(self._db)
        return _snapshot(setting, revision)

    def replace_policy(
        self, *, expected_revision, policy, scope=None
    ) -> ComputerDelegationPolicySnapshot:
        if type(policy) is not ComputerDelegationPolicy:
            raise ValueError("computer_delegation_policy_invalid")
        try:
            if self._transactions is not None:
                self._transactions.require_active_for_connection(scope, connection=self._db)
            elif scope is not None:
                raise ValueError("canonical_setting_scope_unowned")
            boundary = (
                nullcontext()
                if self._transactions is not None
                else SQLiteUnitOfWork(self._db).transaction()
            )
            with boundary:
                self.inspect()
                return _snapshot(
                    *self.replace_in_transaction(
                        scope=scope,
                        expected_revision=expected_revision,
                        value=policy.value(),
                        require_valid_current=computer_delegation_policy_from_value,
                    )
                )
        except CanonicalSettingRevisionConflict:
            raise ComputerDelegationPolicyRevisionConflict(
                "computer_delegation_policy_revision_conflict"
            ) from None

    def initialize(self, *, scope):
        """Retain SQLite's atomic conversion within the selected caller's writer."""
        from .migration import migrate_legacy_in_current_transaction

        if self._transactions is None:
            raise ValueError("canonical_setting_scope_unowned")
        self._transactions.require_active_for_connection(scope, connection=self._db)
        migrate_legacy_in_current_transaction(self._db)


def read_computer_delegation_policy(connection) -> ComputerDelegationPolicySnapshot:
    """Read in the caller's transaction when one already protects admission."""
    return SQLiteComputerDelegationPolicyStore(connection).inspect()
