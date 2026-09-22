"""Compose persistence and command admission for computer-delegation ceilings."""

from contextlib import closing

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.computer_delegation_policy import (
    SQLiteComputerDelegationPolicyStore,
    migrate_legacy_agent_run_defaults,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicyRevisionConflict,
    computer_delegation_policy_from_value,
    validate_policy_revision,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy
from branespace.kernel.services.permissions.computer_delegation_policy import (
    ComputerDelegationPolicyService,
)

_COMMAND = "kernel.computer_delegation_policy.replace"
_POLICY = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, ("local.http",)),))


class ComputerDelegationPolicyUnavailable(RuntimeError):
    pass


class ComputerDelegationPolicyRejected(ComputerDelegationPolicyUnavailable):
    pass


class ComputerDelegationPolicyConflict(ComputerDelegationPolicyUnavailable):
    pass


class ComputerDelegationPolicyOutcomeUnknown(ComputerDelegationPolicyUnavailable):
    pass


def initialize_computer_delegation_policy(*, home) -> None:
    """Run the eventful legacy conversion explicitly during local composition."""
    committed = False
    try:
        with closing(connect_existing_database(database_path(resolve_home(home)))) as connection:
            migrate_legacy_agent_run_defaults(connection)
            committed = True
    except TransactionOutcomeUnknownError:
        raise ComputerDelegationPolicyOutcomeUnknown(
            "computer_delegation_policy_outcome_unknown"
        ) from None
    except Exception:
        if committed:
            raise ComputerDelegationPolicyOutcomeUnknown(
                "computer_delegation_policy_outcome_unknown"
            ) from None
        raise ComputerDelegationPolicyUnavailable(
            "computer_delegation_policy_unavailable"
        ) from None


def inspect_computer_delegation_policy(*, home):
    try:
        with closing(connect_readonly_database(database_path(resolve_home(home)))) as connection:
            return ComputerDelegationPolicyService(
                SQLiteComputerDelegationPolicyStore(connection)
            ).inspect()
    except Exception:
        raise ComputerDelegationPolicyUnavailable(
            "computer_delegation_policy_unavailable"
        ) from None


def replace_computer_delegation_policy(*, home, expected_revision, policy, command_origin):
    try:
        _POLICY.require_allowed(CommandRequest(_COMMAND, command_origin))
        owned = computer_delegation_policy_from_value(policy)
        validate_policy_revision(expected_revision)
    except Exception:
        raise ComputerDelegationPolicyRejected("computer_delegation_policy_invalid") from None
    committed = False
    try:
        with closing(connect_existing_database(database_path(resolve_home(home)))) as connection:
            result = ComputerDelegationPolicyService(
                SQLiteComputerDelegationPolicyStore(connection)
            ).replace(expected_revision=expected_revision, policy=owned.value())
            committed = True
            return result
    except ComputerDelegationPolicyRevisionConflict:
        raise ComputerDelegationPolicyConflict(
            "computer_delegation_policy_revision_conflict"
        ) from None
    except TransactionOutcomeUnknownError:
        raise ComputerDelegationPolicyOutcomeUnknown(
            "computer_delegation_policy_outcome_unknown"
        ) from None
    except Exception:
        if committed:
            raise ComputerDelegationPolicyOutcomeUnknown(
                "computer_delegation_policy_outcome_unknown"
            ) from None
        raise ComputerDelegationPolicyUnavailable(
            "computer_delegation_policy_unavailable"
        ) from None
