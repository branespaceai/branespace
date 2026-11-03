from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.kernel.domain.substrate.events import (
    Event,
    require_non_empty,
    validate_event_payload,
    validate_optional_actor_id,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

EventHandler = Callable[[Event], None]


class EventReadError(RuntimeError):
    """Content-free failure to read the event ledger."""


EVENT_READ_FAILED_REASON = "event ledger could not be read."


@dataclass(frozen=True, slots=True)
class CanonicalEventAppend:
    """One detached append in an already captured history; no effect authority.

    The selected adapter returns its exact event after acknowledged commit and
    confirmed scope cleanup, without a second database read. Provisional values
    cannot escape before commit. This command contains no callback or transaction
    owner and never authorizes replay after uncertainty or cleanup failure.
    """

    expected_history: CoreHistoryAdmission
    event_type: str
    actor_id: str | None
    source: str
    payload: Mapping[str, Any]

    def __post_init__(self):
        if type(self.expected_history) is not CoreHistoryAdmission:
            raise ValueError("Canonical event append requires captured history.")
        event_type = str.__str__(require_non_empty("event_type", self.event_type))
        source = str.__str__(require_non_empty("source", self.source))
        actor = validate_optional_actor_id(self.actor_id)
        payload = to_json_compatible(self.payload)
        validate_event_payload(event_type, source, payload)
        object.__setattr__(self, "event_type", event_type)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "actor_id", None if actor is None else str.__str__(actor))
        object.__setattr__(self, "payload", freeze_json_like(payload))


@dataclass(frozen=True)
class EventReadResult:
    """One bounded ledger row, preserving metadata when its payload is invalid."""

    sequence: int
    event_id: str
    event_type: str
    created_at: str
    event: Event | None
    error: str | None


class EventAppender(Protocol):
    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event: ...


class EventPublisher(Protocol):
    def publish(self, event: Event) -> None: ...


class EventBus(EventPublisher, Protocol):
    def subscribe(self, event_type: str, handler: EventHandler) -> None: ...
