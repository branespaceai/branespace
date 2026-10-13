"""Compose persistence and command admission for computer-delegation ceilings."""

from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicyRevisionConflict,
    computer_delegation_policy_from_value,
    validate_policy_revision,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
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


def initialize_computer_delegation_policy(*, storage_provider: ConversationStorageProvider) -> None:
    """The selected policy store owns startup validation and supported conversion."""
    if storage_provider is None:
        raise TypeError("Computer policy initialization requires selected storage.")
    committed = False
    try:
        with storage_provider.session() as session:
            with session.transaction() as scope:
                session.computer_delegation_policy.initialize(scope=scope)
            committed = True
    except Exception as error:
        if committed or isinstance(error, TransactionOutcomeUnknownError):
            raise ComputerDelegationPolicyOutcomeUnknown(
                "computer_delegation_policy_outcome_unknown"
            ) from None
        raise ComputerDelegationPolicyUnavailable(
            "computer_delegation_policy_unavailable"
        ) from None


def inspect_computer_delegation_policy(*, storage_provider: ConversationStorageProvider):
    if storage_provider is None:
        raise TypeError("Computer policy inspection requires selected storage.")
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            result = ComputerDelegationPolicyService(session.computer_delegation_policy).inspect()
        return result
    except Exception:
        raise ComputerDelegationPolicyUnavailable(
            "computer_delegation_policy_unavailable"
        ) from None


def replace_computer_delegation_policy(
    *, storage_provider: ConversationStorageProvider, expected_revision, policy, command_origin
):
    if storage_provider is None:
        raise TypeError("Computer policy replacement requires selected storage.")
    try:
        _POLICY.require_allowed(CommandRequest(_COMMAND, command_origin))
        owned = computer_delegation_policy_from_value(policy)
        validate_policy_revision(expected_revision)
    except Exception:
        raise ComputerDelegationPolicyRejected("computer_delegation_policy_invalid") from None
    committed = False
    try:
        with storage_provider.session() as session:
            with session.transaction() as scope:
                result = ComputerDelegationPolicyService(
                    session.computer_delegation_policy
                ).replace(
                    expected_revision=expected_revision,
                    policy=owned.value(),
                    scope=scope,
                )
            committed = True
        return result
    except Exception as error:
        if committed or isinstance(error, TransactionOutcomeUnknownError):
            raise ComputerDelegationPolicyOutcomeUnknown(
                "computer_delegation_policy_outcome_unknown"
            ) from None
        if isinstance(error, ComputerDelegationPolicyRevisionConflict):
            raise ComputerDelegationPolicyConflict(
                "computer_delegation_policy_revision_conflict"
            ) from None
        raise ComputerDelegationPolicyUnavailable(
            "computer_delegation_policy_unavailable"
        ) from None
