"""Preserve canonical legacy choices without rewriting their historical facts."""

from branespace.data_layer.sqlite.substrate.settings.legacy_agent_run_defaults import (
    read_legacy_agent_run_defaults,
)
from branespace.data_layer.sqlite.substrate.settings.response_construction_selection import (
    SQLiteResponseConstructionSelectionStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.construction.response_construction_selection import (
    response_construction_selection_from_value,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import captured_run_limits
from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicy,
    computer_delegation_policy_from_value,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

from .store import SQLiteComputerDelegationPolicyStore


def migrate_legacy_agent_run_defaults(connection) -> None:
    """Atomically carry the retired template into its two proper owners once."""
    with SQLiteUnitOfWork(connection).transaction():
        migrate_legacy_in_current_transaction(connection)


def migrate_legacy_in_current_transaction(connection) -> None:
    if not connection.in_transaction:
        raise ValueError("canonical_setting_transaction_required")
    policies = SQLiteComputerDelegationPolicyStore(connection)
    selections = SQLiteResponseConstructionSelectionStore(connection)
    policy, policy_revision = policies.get_current()
    selection, selection_revision = selections.get_current()
    if policy is not None:
        computer_delegation_policy_from_value(policy.value)
    if selection is not None:
        response_construction_selection_from_value(selection.value)
    if policy is not None and selection is not None:
        return
    legacy, _ = read_legacy_agent_run_defaults(connection)
    if legacy is None:
        return
    choices = captured_run_limits(to_json_compatible(legacy.value))
    # The retired template's historical grammar remains exact even though
    # the new policy owner accepts larger user-configured ceilings.
    if choices.computer_allowance > 16 or choices.delegation_lifetime_seconds > 3600:
        raise ValueError("legacy_agent_run_defaults_invalid")
    converted_policy = ComputerDelegationPolicy(
        choices.computer_allowance, choices.delegation_lifetime_seconds
    )
    converted_selection = response_construction_selection_from_value(
        {"operator_provider_ids": choices.response_operators}
    )
    if policy is None:
        policies.replace_in_transaction(
            expected_revision=policy_revision,
            value=converted_policy.value(),
            require_valid_current=computer_delegation_policy_from_value,
        )
    if selection is None:
        selections.replace_in_transaction(
            expected_revision=selection_revision,
            value=converted_selection.value(),
            require_valid_current=response_construction_selection_from_value,
        )
