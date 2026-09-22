"""Transport-neutral inspection and revision replacement boundary."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


class ComputerDelegationPolicyEndpointUnavailable(RuntimeError):
    pass


class ComputerDelegationPolicyEndpointRejected(ComputerDelegationPolicyEndpointUnavailable):
    pass


class ComputerDelegationPolicyEndpointConflict(ComputerDelegationPolicyEndpointUnavailable):
    pass


class ComputerDelegationPolicyEndpointOutcomeUnknown(ComputerDelegationPolicyEndpointUnavailable):
    pass


@dataclass(frozen=True, slots=True)
class ComputerDelegationPolicyProjection:
    revision: int | None
    policy: Mapping[str, object]


class ComputerDelegationPolicyEndpoint(Protocol):
    def inspect(self) -> ComputerDelegationPolicyProjection: ...

    def replace(self, *, expected_revision, policy) -> ComputerDelegationPolicyProjection: ...
