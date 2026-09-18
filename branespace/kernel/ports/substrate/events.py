from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol

from branespace.kernel.domain.substrate.events import Event

EventHandler = Callable[[Event], None]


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
