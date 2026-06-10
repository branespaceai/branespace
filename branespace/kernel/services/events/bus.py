from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.events import Event, require_non_empty
from branespace.kernel.ports.events import EventAppender, EventHandler, EventPublisher


class EventBusDispatchError(RuntimeError):
    """Raised when an in-process event handler fails."""

    def __init__(
        self,
        *,
        event: Event,
        event_type: str,
        handler_index: int,
        cause: BaseException,
    ) -> None:
        self.event = event
        self.event_type = event_type
        self.handler_index = handler_index
        super().__init__(
            f"event handler {handler_index} failed for event type {event_type}: {cause}"
        )


class InMemoryEventBus:
    def __init__(self) -> None:
        self._handlers_by_type: dict[str, list[EventHandler]] = {}

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        normalized_event_type = require_non_empty("event_type", event_type)
        if not callable(handler):
            raise TypeError("event handler must be callable.")
        self._handlers_by_type.setdefault(normalized_event_type, []).append(handler)

    def publish(self, event: Event) -> None:
        handlers = tuple(self._handlers_by_type.get(event.event_type, ()))
        for index, handler in enumerate(handlers):
            try:
                handler(event)
            except Exception as exc:
                raise EventBusDispatchError(
                    event=event,
                    event_type=event.event_type,
                    handler_index=index,
                    cause=exc,
                ) from exc


class PublishingEventAppender:
    def __init__(self, *, events: EventAppender, publisher: EventPublisher) -> None:
        self._events = events
        self._publisher = publisher

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        event = self._events.append(
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=payload,
        )
        self._publisher.publish(event)
        return event
