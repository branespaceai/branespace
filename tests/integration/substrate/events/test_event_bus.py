from __future__ import annotations

import tempfile
import unittest
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Any

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.branes import (
    Brane,
    Relation,
    RelationParticipant,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.substrate.events.bus import (
    EventBusDispatchError,
    EventDispatchScopeError,
    InMemoryEventBus,
    PublishingEventAppender,
    PublishingTransactionManager,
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

    def test_subscribers_cannot_mutate_published_event_payload(self) -> None:
        bus = InMemoryEventBus()
        observed_payloads: list[Mapping[str, Any]] = []

        def mutating_handler(received_event: Event) -> None:
            with self.assertRaises(TypeError):
                received_event.payload["mutated_by"] = "first"
            with self.assertRaises(TypeError):
                received_event.payload["nested"]["value"] = "changed"
            with self.assertRaises(AttributeError):
                received_event.payload["items"].append({"value": 3})

        bus.subscribe("kernel.job.created", mutating_handler)
        bus.subscribe(
            "kernel.job.created",
            lambda received_event: observed_payloads.append(received_event.payload),
        )
        persisted_event = event(
            event_type="kernel.job.created",
            payload={
                "job_id": "job-1",
                "nested": {"value": "original"},
                "items": [{"value": 1}, {"value": 2}],
            },
        )

        bus.publish(persisted_event)

        self.assertEqual(observed_payloads[0]["job_id"], "job-1")
        self.assertEqual(observed_payloads[0]["nested"], {"value": "original"})
        self.assertEqual(observed_payloads[0]["items"], [{"value": 1}, {"value": 2}])


class PublishingEventAppenderTests(unittest.TestCase):
    def test_requires_post_commit_dispatch_scope(self) -> None:
        call_order: list[str] = []
        durable_appender = FakeEventAppender(call_order=call_order)
        bus = FakeEventPublisher(call_order=call_order)
        appender = PublishingEventAppender(events=durable_appender, publisher=bus)

        with self.assertRaises(EventDispatchScopeError):
            appender.append(
                event_type="kernel.job.created",
                actor_id="system",
                source="kernel.runtime",
                payload={"job_id": "job-1"},
            )

        self.assertEqual(call_order, [])
        self.assertEqual(bus.published, [])

    def test_appends_to_durable_ledger_before_publishing(self) -> None:
        call_order: list[str] = []
        durable_appender = FakeEventAppender(call_order=call_order)
        bus = FakeEventPublisher(call_order=call_order)
        appender = PublishingEventAppender(events=durable_appender, publisher=bus)
        transactions = PublishingTransactionManager(
            transactions=FakeTransactionManager(call_order=call_order),
            publisher=bus,
        )

        with transactions.transaction():
            persisted_event = appender.append(
                event_type="kernel.job.created",
                actor_id="system",
                source="kernel.runtime",
                payload={"job_id": "job-1"},
            )

        self.assertEqual(call_order, ["begin", "append", "commit", "publish"])
        self.assertEqual(persisted_event.id, "event-1")
        self.assertEqual(bus.published, [persisted_event])

    def test_does_not_publish_when_durable_append_fails(self) -> None:
        call_order: list[str] = []
        durable_appender = FakeEventAppender(call_order=call_order, fail=True)
        bus = FakeEventPublisher(call_order=call_order)
        appender = PublishingEventAppender(events=durable_appender, publisher=bus)
        transactions = PublishingTransactionManager(
            transactions=FakeTransactionManager(call_order=call_order),
            publisher=bus,
        )

        with self.assertRaises(RuntimeError), transactions.transaction():
            appender.append(
                event_type="kernel.job.created",
                actor_id="system",
                source="kernel.runtime",
                payload={"job_id": "job-1"},
            )

        self.assertEqual(call_order, ["begin", "append", "rollback"])
        self.assertEqual(bus.published, [])

    def test_publishes_after_surrounding_transaction_commits(self) -> None:
        call_order: list[str] = []
        durable_appender = FakeEventAppender(call_order=call_order)
        bus = FakeEventPublisher(call_order=call_order)
        appender = PublishingEventAppender(events=durable_appender, publisher=bus)
        transactions = PublishingTransactionManager(
            transactions=FakeTransactionManager(call_order=call_order),
            publisher=bus,
        )

        with transactions.transaction():
            persisted_event = appender.append(
                event_type="kernel.job.created",
                actor_id="system",
                source="kernel.runtime",
                payload={"job_id": "job-1"},
            )

        self.assertEqual(call_order, ["begin", "append", "commit", "publish"])
        self.assertEqual(bus.published, [persisted_event])

    def test_does_not_publish_event_rolled_back_by_surrounding_transaction(self) -> None:
        published: list[Event] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                publisher = ListEventPublisher(published)
                service = BraneRegistryService(
                    branes=FailingBraneStore(),
                    relations=UnusedRelationStore(),
                    events=PublishingEventAppender(
                        events=SQLiteEventStore(connection),
                        publisher=publisher,
                    ),
                    transactions=PublishingTransactionManager(
                        transactions=SQLiteUnitOfWork(connection),
                        publisher=publisher,
                    ),
                )

                with self.assertRaisesRegex(RuntimeError, "projection failed"):
                    service.create_brane(brane_type="core.message", actor_id="user")

                persisted_events = SQLiteEventStore(connection).list_events()

        self.assertEqual(published, [])
        self.assertEqual(persisted_events, ())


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


class FakeTransactionManager:
    def __init__(self, *, call_order: list[str]) -> None:
        self._call_order = call_order
        self._active_scope: TransactionScope | None = None

    def transaction(self):
        return FakeTransaction(self)

    def require_active(self, scope: TransactionScope | None) -> None:
        if scope is None or scope is not self._active_scope:
            raise TransactionScopeError("fake transaction scope is not active")


class FakeTransaction:
    def __init__(self, manager: FakeTransactionManager) -> None:
        self._manager = manager

    def __enter__(self) -> TransactionScope:
        self._manager._call_order.append("begin")
        scope = TransactionScope()
        self._manager._active_scope = scope
        return scope

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self._manager._active_scope = None
        if exc_type is None:
            self._manager._call_order.append("commit")
        else:
            self._manager._call_order.append("rollback")
        return None


class ListEventPublisher:
    def __init__(self, published: list[Event]) -> None:
        self._published = published

    def publish(self, event: Event) -> None:
        self._published.append(event)


class FailingBraneStore:
    def create_brane(self, **_kwargs: object) -> Brane:
        raise RuntimeError("projection failed")

    def get_brane(self, _brane_id: str) -> Brane | None:
        return None


class UnusedRelationStore:
    def create_relation(
        self,
        *,
        relation_id: str,
        relation_type: str,
        participants: tuple[RelationParticipant, ...],
        source_event_id: str,
        weight: float,
        schema_version: int,
    ) -> Relation:
        raise AssertionError("relation store should not be used")

    def get_relation(self, _relation_id: str) -> Relation | None:
        return None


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
