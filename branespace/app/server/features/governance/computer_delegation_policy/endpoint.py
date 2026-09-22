"""Compose the trusted local facade for computer delegation policy ceilings."""

from branespace.app.services.governance.computer_delegation_policy import (
    ComputerDelegationPolicyConflict,
    ComputerDelegationPolicyOutcomeUnknown,
    ComputerDelegationPolicyRejected,
    ComputerDelegationPolicyUnavailable,
    inspect_computer_delegation_policy,
    replace_computer_delegation_policy,
)
from branespace.surfaces.http.features.governance.computer_delegation_policy.contracts import (
    ComputerDelegationPolicyEndpointConflict,
    ComputerDelegationPolicyEndpointOutcomeUnknown,
    ComputerDelegationPolicyEndpointRejected,
    ComputerDelegationPolicyEndpointUnavailable,
    ComputerDelegationPolicyProjection,
)


class AppComputerDelegationPolicyEndpoint:
    def __init__(self, *, app_home):
        self._home = app_home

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
            result = operation(home=self._home, **arguments)
        except ComputerDelegationPolicyConflict:
            raise ComputerDelegationPolicyEndpointConflict from None
        except ComputerDelegationPolicyRejected:
            raise ComputerDelegationPolicyEndpointRejected from None
        except ComputerDelegationPolicyOutcomeUnknown:
            raise ComputerDelegationPolicyEndpointOutcomeUnknown from None
        except ComputerDelegationPolicyUnavailable:
            raise ComputerDelegationPolicyEndpointUnavailable from None
        try:
            return ComputerDelegationPolicyProjection(result.revision, result.policy.value())
        except AttributeError, TypeError, ValueError:
            if mutation:
                raise ComputerDelegationPolicyEndpointOutcomeUnknown from None
            raise ComputerDelegationPolicyEndpointUnavailable from None
