from __future__ import annotations

import unittest
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.events import Event
from branespace.kernel.services.events.bus import (
    EventBusDispatchError,
    InMemoryEventBus,
    PublishingEventAppender,
)


class EventBusTests(unittest.TestCase):
    def test_subscriber_receives_only_matching_event_type(self) -> None:
        bus = InMemoryEventBus()
        received: list[Event] = []
        bus.subscribe("kernel.job.created", received.append)

        matching_event = event(event_type="kernel.job.created")
        bus.publish(event(event_type="kernel.setting.set"))
        bus.publish(matching_event)

        self.assertEqual(received, [matching_event])

    def test_publish_without_subscribers_is_noop(self) -> None:
        bus = InMemoryEventBus()

        bus.publish(event(event_type="kernel.job.created"))

    def test_multiple_subscribers_receive_events_in_registration_order(self) -> None:
        bus = InMemoryEventBus()
        calls: list[str] = []
        bus.subscribe("kernel.job.created", lambda received_event: calls.append("first"))
        bus.subscribe("kernel.job.created", lambda received_event: calls.append("second"))

        bus.publish(event(event_type="kernel.job.created"))

        self.assertEqual(calls, ["first", "second"])

    def test_handler_failure_is_surfaced_deterministically(self) -> None:
        bus = InMemoryEventBus()
        calls: list[str] = []

        def failing_handler(received_event: Event) -> None:
            calls.append("failing")
            raise RuntimeError("handler failed")

        bus.subscribe("kernel.job.created", failing_handler)
        bus.subscribe("kernel.job.created", lambda received_event: calls.append("after"))
        published_event = event(event_type="kernel.job.created")

        with self.assertRaises(EventBusDispatchError) as captured:
            bus.publish(published_event)

        self.assertEqual(calls, ["failing"])
        self.assertIs(captured.exception.event, published_event)
        self.assertEqual(captured.exception.event_type, "kernel.job.created")
        self.assertEqual(captured.exception.handler_index, 0)

    def test_bus_passes_the_persisted_event_without_mutating_it(self) -> None:
        bus = InMemoryEventBus()
        received: list[Event] = []
        persisted_event = event(event_type="kernel.job.created", payload={"job_id": "job-1"})
        bus.subscribe("kernel.job.created", received.append)

        bus.publish(persisted_event)

        self.assertIs(received[0], persisted_event)
        self.assertEqual(persisted_event.payload, {"job_id": "job-1"})


class PublishingEventAppenderTests(unittest.TestCase):
    def test_appends_to_durable_ledger_before_publishing(self) -> None:
        call_order: list[str] = []
        durable_appender = FakeEventAppender(call_order=call_order)
        bus = FakeEventPublisher(call_order=call_order)
        appender = PublishingEventAppender(events=durable_appender, publisher=bus)

        persisted_event = appender.append(
            event_type="kernel.job.created",
            actor_id="system",
            source="kernel.runtime",
            payload={"job_id": "job-1"},
        )

        self.assertEqual(call_order, ["append", "publish"])
        self.assertEqual(persisted_event.id, "event-1")
        self.assertEqual(bus.published, [persisted_event])

    def test_does_not_publish_when_durable_append_fails(self) -> None:
        call_order: list[str] = []
        durable_appender = FakeEventAppender(call_order=call_order, fail=True)
        bus = FakeEventPublisher(call_order=call_order)
        appender = PublishingEventAppender(events=durable_appender, publisher=bus)

        with self.assertRaises(RuntimeError):
            appender.append(
                event_type="kernel.job.created",
                actor_id="system",
                source="kernel.runtime",
                payload={"job_id": "job-1"},
            )

        self.assertEqual(call_order, ["append"])
        self.assertEqual(bus.published, [])


class FakeEventAppender:
    def __init__(self, *, call_order: list[str], fail: bool = False) -> None:
        self._call_order = call_order
        self._fail = fail

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        self._call_order.append("append")
        if self._fail:
            raise RuntimeError("append failed")
        return event(
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=dict(payload),
        )


class FakeEventPublisher:
    def __init__(self, *, call_order: list[str]) -> None:
        self._call_order = call_order
        self.published: list[Event] = []

    def publish(self, event: Event) -> None:
        self._call_order.append("publish")
        self.published.append(event)


def event(
    *,
    event_type: str,
    actor_id: str | None = None,
    source: str = "kernel.test",
    payload: dict[str, Any] | None = None,
) -> Event:
    return Event(
        sequence=1,
        id="event-1",
        event_type=event_type,
        actor_id=actor_id,
        source=source,
        payload=payload or {},
        created_at="2026-06-10T00:00:00.000Z",
    )


if __name__ == "__main__":
    unittest.main()
