"""Compose the trusted local Shell facade for saved request defaults."""

from branespace.app.services.agents.runs.defaults import (
    AgentRunDefaultsConflict,
    AgentRunDefaultsOutcomeUnknown,
    AgentRunDefaultsRejected,
    AgentRunDefaultsUnavailable,
    inspect_agent_run_defaults,
    replace_agent_run_defaults,
)
from branespace.surfaces.http.features.agents.agent_runs.defaults.contracts import (
    AgentRunDefaultsEndpointConflict,
    AgentRunDefaultsEndpointOutcomeUnknown,
    AgentRunDefaultsEndpointRejected,
    AgentRunDefaultsEndpointUnavailable,
    AgentRunDefaultsProjection,
)


class AppAgentRunDefaultsEndpoint:
    def __init__(self, *, app_home):
        self._home = app_home

    def inspect(self):
        return self._call(inspect_agent_run_defaults)

    def replace(self, *, expected_revision, defaults):
        return self._call(
            replace_agent_run_defaults,
            expected_revision=expected_revision,
            defaults=defaults,
            command_origin="local.http",
        )

    def _call(self, operation, **arguments):
        try:
            result = operation(home=self._home, **arguments)
        except AgentRunDefaultsConflict:
            raise AgentRunDefaultsEndpointConflict from None
        except AgentRunDefaultsRejected:
            raise AgentRunDefaultsEndpointRejected from None
        except AgentRunDefaultsOutcomeUnknown:
            raise AgentRunDefaultsEndpointOutcomeUnknown from None
        except AgentRunDefaultsUnavailable:
            raise AgentRunDefaultsEndpointUnavailable from None
        return AgentRunDefaultsProjection(result.revision, result.defaults.value())
