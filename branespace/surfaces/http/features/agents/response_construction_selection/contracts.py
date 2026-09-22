"""Transport-neutral inspection and revision replacement boundary."""

from dataclasses import dataclass
from typing import Protocol


class ResponseConstructionSelectionEndpointUnavailable(RuntimeError):
    pass


class ResponseConstructionSelectionEndpointRejected(
    ResponseConstructionSelectionEndpointUnavailable
):
    pass


class ResponseConstructionSelectionEndpointConflict(
    ResponseConstructionSelectionEndpointUnavailable
):
    pass


class ResponseConstructionSelectionEndpointOutcomeUnknown(
    ResponseConstructionSelectionEndpointUnavailable
):
    pass


@dataclass(frozen=True, slots=True)
class ResponseConstructionSelectionProjection:
    revision: int | None
    operator_provider_ids: tuple[str, ...] | None


class ResponseConstructionSelectionEndpoint(Protocol):
    def inspect(self) -> ResponseConstructionSelectionProjection: ...

    def replace(
        self, *, expected_revision, operator_provider_ids
    ) -> ResponseConstructionSelectionProjection: ...
