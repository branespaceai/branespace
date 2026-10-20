from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from branespace.kernel.domain.substrate.events import (
    Event,
    require_non_empty,
)
from branespace.kernel.ports.substrate.events import EventAppender, EventHandler, EventPublisher
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)

_EVENT_DISPATCH_BUFFERS: ContextVar[tuple[EventDispatchBuffer, ...]] = ContextVar(
    "event_dispatch_buffers",
    default=(),
)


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


class EventDispatchScopeError(RuntimeError):
    """Raised when event publishing is wired without a post-commit dispatch scope."""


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
        buffer = active_dispatch_buffer_for(self._publisher)
        if buffer is None:
            raise EventDispatchScopeError(
                "PublishingEventAppender requires PublishingTransactionManager."
            )

        event = self._events.append(
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=payload,
        )
        buffer.events.append(event)
        return event


class PublishingTransactionManager:
    def __init__(
        self,
        *,
        transactions: ScopedTransactionManager,
        publisher: EventPublisher,
    ) -> None:
        self._transactions = transactions
        self._publisher = publisher

    @contextmanager
    def transaction(self) -> Iterator[TransactionScope]:
        buffer = EventDispatchBuffer(publisher=self._publisher)
        buffers = _EVENT_DISPATCH_BUFFERS.get()
        token = _EVENT_DISPATCH_BUFFERS.set((*buffers, buffer))
        events_to_publish: tuple[Event, ...] = ()

        try:
            with self._transactions.transaction() as scope:
                yield scope
            events_to_publish = tuple(buffer.events)
        finally:
            _EVENT_DISPATCH_BUFFERS.reset(token)

        for event in events_to_publish:
            self._publisher.publish(event)

    def require_active(self, scope: TransactionScope | None) -> None:
        self._transactions.require_active(scope)


class EventDispatchBuffer:
    def __init__(self, *, publisher: EventPublisher) -> None:
        self.publisher = publisher
        self.events: list[Event] = []


def active_dispatch_buffer_for(publisher: EventPublisher) -> EventDispatchBuffer | None:
    for buffer in reversed(_EVENT_DISPATCH_BUFFERS.get()):
        if buffer.publisher is publisher:
            return buffer
    return None
