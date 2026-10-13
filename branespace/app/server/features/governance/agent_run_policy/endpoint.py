"""Compose the trusted local facade for Agent model-round policy."""

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.agent_run_policy import (
    AgentRunPolicyConflict,
    AgentRunPolicyOutcomeUnknown,
    AgentRunPolicyRejected,
    inspect_agent_run_policy,
    replace_agent_run_policy,
)
from branespace.surfaces.http.features.governance.agent_run_policy.contracts import (
    AgentRunPolicyEndpointConflict,
    AgentRunPolicyEndpointOutcomeUnknown,
    AgentRunPolicyEndpointRejected,
    AgentRunPolicyEndpointUnavailable,
    AgentRunPolicyProjection,
)


class AppAgentRunPolicyEndpoint:
    def __init__(self, *, app_home, storage_provider=None):
        self._home = app_home
        self._storage_provider = storage_provider

    def inspect(self):
        return self._call(inspect_agent_run_policy)

    def replace(self, *, expected_revision, policy):
        return self._call(
            replace_agent_run_policy,
            mutation=True,
            expected_revision=expected_revision,
            policy=policy,
            command_origin="local.http",
        )

    def _call(self, operation, *, mutation=False, **arguments):
        try:
            if self._storage_provider is None:
                self._storage_provider = select_core_storage(self._home).conversation_storage()
            result = operation(
                home=self._home, storage_provider=self._storage_provider, **arguments
            )
        except AgentRunPolicyConflict:
            raise AgentRunPolicyEndpointConflict from None
        except AgentRunPolicyRejected:
            raise AgentRunPolicyEndpointRejected from None
        except AgentRunPolicyOutcomeUnknown:
            raise AgentRunPolicyEndpointOutcomeUnknown from None
        except Exception:
            raise AgentRunPolicyEndpointUnavailable from None
        try:
            return AgentRunPolicyProjection(result.revision, result.policy.value())
        except AttributeError, TypeError, ValueError:
            if mutation:
                raise AgentRunPolicyEndpointOutcomeUnknown from None
            raise AgentRunPolicyEndpointUnavailable from None
