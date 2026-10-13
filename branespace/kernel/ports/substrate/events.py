from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.kernel.domain.substrate.events import Event

EventHandler = Callable[[Event], None]


class EventReadError(RuntimeError):
    """Content-free failure to read the event ledger."""


EVENT_READ_FAILED_REASON = "event ledger could not be read."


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
