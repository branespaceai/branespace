"""Exact direct-resource writes; inert inputs and a private local response ticket."""

from dataclasses import dataclass

from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.substrate.events import Event

from .._journals.direct_invocations import RESERVATION_FIELDS
from .._protocol.values import bounded_value, record
from .response_custody import _PreparedTypedResponse


class DirectResourceCompletionRequired(ValueError):
    """No mutation occurred; exact held-dispatch completion needs its full fence."""


def _base(value):
    return bounded_value(parse_capability_invocation_trace_payload(value), maximum_bytes=32768)


def _events(value):
    if (
        type(value) is not tuple
        or not 1 <= len(value) <= 2
        or any(type(event) is not Event for event in value)
    ):
        raise ValueError("oauth_direct_expected_prefix_invalid")
    return value


@dataclass(frozen=True, slots=True, repr=False)
class ReserveDirectResource:
    base: object
    reservation_fields: object

    def __post_init__(self):
        object.__setattr__(self, "base", _base(self.base))
        object.__setattr__(
            self,
            "reservation_fields",
            bounded_value(
                record(
                    self.reservation_fields,
                    RESERVATION_FIELDS - {"oauth_fences"},
                ),
                maximum_bytes=16384,
            ),
        )


@dataclass(frozen=True, slots=True, repr=False)
class DispatchDirectResource:
    base: object
    expected_events: tuple
    protected_resource_dispatch: object

    def __post_init__(self):
        object.__setattr__(self, "base", _base(self.base))
        object.__setattr__(self, "expected_events", _events(self.expected_events))
        object.__setattr__(
            self,
            "protected_resource_dispatch",
            bounded_value(
                self.protected_resource_dispatch,
                maximum_bytes=16384,
            ),
        )


@dataclass(frozen=True, slots=True, repr=False)
class SettleDirectResource:
    base: object
    expected_events: tuple
    prepared_response: _PreparedTypedResponse

    def __post_init__(self):
        object.__setattr__(self, "base", _base(self.base))
        object.__setattr__(self, "expected_events", _events(self.expected_events))
        if type(self.prepared_response) is not _PreparedTypedResponse:
            raise ValueError("oauth_direct_prepared_response_invalid")
