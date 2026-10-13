"""Compose the trusted local facade for computer delegation policy ceilings."""

from branespace.app.services.governance.computer_delegation_policy import (
    ComputerDelegationPolicyConflict,
    ComputerDelegationPolicyOutcomeUnknown,
    ComputerDelegationPolicyRejected,
    inspect_computer_delegation_policy,
    replace_computer_delegation_policy,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.surfaces.http.features.governance.computer_delegation_policy.contracts import (
    ComputerDelegationPolicyEndpointConflict,
    ComputerDelegationPolicyEndpointOutcomeUnknown,
    ComputerDelegationPolicyEndpointRejected,
    ComputerDelegationPolicyEndpointUnavailable,
    ComputerDelegationPolicyProjection,
)


class AppComputerDelegationPolicyEndpoint:
    def __init__(self, *, storage_provider: ConversationStorageProvider):
        if storage_provider is None:
            raise TypeError("Computer policy composition requires selected storage.")
        self._storage_provider = storage_provider

    def inspect(self):
        return self._call(inspect_computer_delegation_policy)

    def replace(self, *, expected_revision, policy):
        return self._call(
            replace_computer_delegation_policy,
            mutation=True,
            expected_revision=expected_revision,
            policy=policy,
            command_origin="local.http",
        )

    def _call(self, operation, *, mutation=False, **arguments):
        try:
            result = operation(storage_provider=self._storage_provider, **arguments)
        except ComputerDelegationPolicyConflict:
            raise ComputerDelegationPolicyEndpointConflict from None
        except ComputerDelegationPolicyRejected:
            raise ComputerDelegationPolicyEndpointRejected from None
        except ComputerDelegationPolicyOutcomeUnknown:
            raise ComputerDelegationPolicyEndpointOutcomeUnknown from None
        except Exception:
            raise ComputerDelegationPolicyEndpointUnavailable from None
        try:
            return ComputerDelegationPolicyProjection(result.revision, result.policy.value())
        except AttributeError, TypeError, ValueError:
            if mutation:
                raise ComputerDelegationPolicyEndpointOutcomeUnknown from None
            raise ComputerDelegationPolicyEndpointUnavailable from None
