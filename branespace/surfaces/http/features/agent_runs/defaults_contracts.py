"""Closed host request defaults, without grant or Run authority."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


class AgentRunDefaultsEndpointUnavailable(RuntimeError):
    pass


class AgentRunDefaultsEndpointRejected(AgentRunDefaultsEndpointUnavailable):
    pass


class AgentRunDefaultsEndpointConflict(AgentRunDefaultsEndpointUnavailable):
    pass


class AgentRunDefaultsEndpointOutcomeUnknown(AgentRunDefaultsEndpointUnavailable):
    pass


@dataclass(frozen=True, slots=True)
class AgentRunDefaultsProjection:
    revision: int | None
    defaults: Mapping[str, object]


class AgentRunDefaultsEndpoint(Protocol):
    def inspect(self) -> AgentRunDefaultsProjection: ...

    def replace(self, *, expected_revision, defaults) -> AgentRunDefaultsProjection: ...
