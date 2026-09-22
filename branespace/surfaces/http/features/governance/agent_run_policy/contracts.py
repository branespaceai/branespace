"""Transport-neutral inspection and revision replacement boundary."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


class AgentRunPolicyEndpointUnavailable(RuntimeError):
    pass


class AgentRunPolicyEndpointRejected(AgentRunPolicyEndpointUnavailable):
    pass


class AgentRunPolicyEndpointConflict(AgentRunPolicyEndpointUnavailable):
    pass


class AgentRunPolicyEndpointOutcomeUnknown(AgentRunPolicyEndpointUnavailable):
    pass


@dataclass(frozen=True, slots=True)
class AgentRunPolicyProjection:
    revision: int | None
    policy: Mapping[str, object]


class AgentRunPolicyEndpoint(Protocol):
    def inspect(self) -> AgentRunPolicyProjection: ...

    def replace(self, *, expected_revision, policy) -> AgentRunPolicyProjection: ...
