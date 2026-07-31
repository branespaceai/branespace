from __future__ import annotations

import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionDefaultRecord,
    ConnectionOrigin,
    ConnectionRecord,
    ConnectionStatus,
    ConnectionValidationError,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.connections.service import ConnectionLifecycleService


class ConnectionLifecycleServiceTests(unittest.TestCase):
    def test_create_persists_projection_and_appends_created_event(self) -> None:
        store = FakeConnectionStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=transactions,
        )

        record = service.create(
            connection_id=CONNECTION_ID,
            display_name="OpenAI personal",
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            declaring_plugin_id="ai.branespace.provider.openai",
            connection_type_digest=DIGEST,
            settings={"organization_id": "org_123"},
            secret_refs={"api_key": "os:openai.personal"},
            origin=ORIGIN,
            actor_id="user",
        )

        self.assertEqual(record.connection_id, CONNECTION_ID)
        self.assertIs(record.status, ConnectionStatus.ACTIVE)
        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(store.records[CONNECTION_ID], record)
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], CONNECTION_CREATED_EVENT_TYPE)
        self.assertEqual(events.appended[0]["source"], CONNECTION_EVENT_SOURCE)
        self.assertEqual(events.appended[0]["payload"]["connection_id"], CONNECTION_ID)
        self.assertEqual(
            events.appended[0]["payload"]["secret_refs"], {"api_key": "os:openai.personal"}
        )

    def test_update_replaces_settings_and_refs_and_rejects_deleted(self) -> None:
        store = FakeConnectionStore.with_active_openai()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=transactions,
        )

        updated = service.update(
            connection_id=CONNECTION_ID,
            display_name="OpenAI team",
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            declaring_plugin_id="ai.branespace.provider.openai",
            connection_type_digest=DIGEST,
            settings={"base_url": "https://api.openai.com/v1"},
            secret_refs={"api_key": "os:openai.team"},
            origin=ORIGIN,
            actor_id="user",
        )
        store.records[CONNECTION_ID] = deleted_record(updated)

        self.assertEqual(updated.display_name, "OpenAI team")
        self.assertEqual(updated.settings, {"base_url": "https://api.openai.com/v1"})
        self.assertEqual(events.appended[-1]["event_type"], CONNECTION_UPDATED_EVENT_TYPE)
        self.assertEqual(len(events.appended), 1)
        with self.assertRaisesRegex(ConnectionValidationError, "connection is deleted"):
            service.update(
                connection_id=CONNECTION_ID,
                display_name="OpenAI deleted",
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                declaring_plugin_id="ai.branespace.provider.openai",
                connection_type_digest=DIGEST,
                settings={},
                secret_refs={"api_key": "os:openai.deleted"},
                origin=ORIGIN,
                actor_id="user",
            )
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(transactions.calls, ["begin", "commit", "begin", "rollback"])

    def test_update_rejects_connection_type_rebinding_without_event(self) -> None:
        store = FakeConnectionStore.with_active_openai()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=transactions,
        )

        with self.assertRaisesRegex(ConnectionValidationError, "connection type mismatch"):
            service.update(
                connection_id=CONNECTION_ID,
                display_name="Ollama runtime",
                connection_type_id="ai.branespace.provider.ollama.connection.runtime",
                declaring_plugin_id="ai.branespace.provider.openai",
                connection_type_digest=DIGEST,
                settings={},
                secret_refs={"api_key": "os:openai.personal"},
                origin=ORIGIN,
                actor_id="user",
            )

        self.assertEqual(store.records[CONNECTION_ID], active_record())
        self.assertEqual(events.appended, [])
        self.assertEqual(transactions.calls, ["begin", "rollback"])

    def test_update_rejects_declaring_plugin_rebinding_without_event(self) -> None:
        store = FakeConnectionStore.with_active_openai()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=transactions,
        )

        with self.assertRaisesRegex(ConnectionValidationError, "declaring plugin mismatch"):
            service.update(
                connection_id=CONNECTION_ID,
                display_name="OpenAI via other plugin",
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                declaring_plugin_id="ai.branespace.provider.other",
                connection_type_digest=DIGEST,
                settings={},
                secret_refs={"api_key": "os:openai.personal"},
                origin=ORIGIN,
                actor_id="user",
            )

        self.assertEqual(store.records[CONNECTION_ID], active_record())
        self.assertEqual(events.appended, [])
        self.assertEqual(transactions.calls, ["begin", "rollback"])

    def test_disable_and_delete_are_noop_when_already_in_target_terminal_state(self) -> None:
        store = FakeConnectionStore.with_active_openai()
        events = FakeEventAppender()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=FakeTransactionManager(),
        )

        first_disable = service.disable(connection_id=CONNECTION_ID, origin=ORIGIN, actor_id="user")
        second_disable = service.disable(
            connection_id=CONNECTION_ID, origin=ORIGIN, actor_id="user"
        )
        first_delete = service.delete(connection_id=CONNECTION_ID, origin=ORIGIN, actor_id="user")
        second_delete = service.delete(connection_id=CONNECTION_ID, origin=ORIGIN, actor_id="user")

        self.assertFalse(first_disable.already_disabled)
        self.assertTrue(second_disable.already_disabled)
        self.assertFalse(first_delete.already_deleted)
        self.assertTrue(second_delete.already_deleted)
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            [CONNECTION_DISABLED_EVENT_TYPE, CONNECTION_DELETED_EVENT_TYPE],
        )

    def test_set_global_default_requires_active_matching_connection(self) -> None:
        store = FakeConnectionStore.with_active_openai()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=transactions,
        )

        default = service.set_global_default(
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            connection_id=CONNECTION_ID,
            origin=ORIGIN,
            actor_id="user",
        )

        self.assertEqual(default.connection_id, CONNECTION_ID)
        self.assertEqual(events.appended[-1]["event_type"], CONNECTION_DEFAULT_SET_EVENT_TYPE)
        self.assertEqual(len(events.appended), 1)
        with self.assertRaisesRegex(ConnectionValidationError, "connection type mismatch"):
            service.set_global_default(
                connection_type_id="ai.branespace.provider.ollama.connection.runtime",
                connection_id=CONNECTION_ID,
                origin=ORIGIN,
                actor_id="user",
            )
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(transactions.calls, ["begin", "commit", "begin", "rollback"])

    def test_create_in_current_transaction_appends_event_without_starting_nested_transaction(
        self,
    ) -> None:
        store = FakeConnectionStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=transactions,
        )

        with transactions.transaction():
            record = service.create_in_current_transaction(
                connection_id=CONNECTION_ID,
                display_name="OpenAI personal",
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                declaring_plugin_id="ai.branespace.provider.openai",
                connection_type_digest=DIGEST,
                settings={"organization_id": "org_123"},
                secret_refs={"api_key": "os:openai.personal"},
                origin=ORIGIN,
                actor_id="user",
            )

        self.assertEqual(record.connection_id, CONNECTION_ID)
        self.assertIs(record.status, ConnectionStatus.ACTIVE)
        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(store.records[CONNECTION_ID], record)
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], CONNECTION_CREATED_EVENT_TYPE)
        self.assertEqual(events.appended[0]["source"], CONNECTION_EVENT_SOURCE)
        self.assertEqual(events.appended[0]["payload"]["connection_id"], CONNECTION_ID)

    def test_set_global_default_in_current_transaction_appends_event_without_nested_transaction(
        self,
    ) -> None:
        store = FakeConnectionStore.with_active_openai()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=transactions,
        )

        with transactions.transaction():
            default = service.set_global_default_in_current_transaction(
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=CONNECTION_ID,
                origin=ORIGIN,
                actor_id="user",
            )

        self.assertEqual(default.connection_id, CONNECTION_ID)
        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(store.defaults[OPENAI_CONNECTION_TYPE_ID], default)
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], CONNECTION_DEFAULT_SET_EVENT_TYPE)
        self.assertEqual(events.appended[0]["payload"]["connection_id"], CONNECTION_ID)

    def test_delete_in_current_transaction_preserves_event_and_noop_without_nested_transaction(
        self,
    ) -> None:
        store = FakeConnectionStore.with_active_openai()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=transactions,
        )

        with transactions.transaction():
            first_delete = service.delete_in_current_transaction(
                connection_id=CONNECTION_ID,
                origin=ORIGIN,
                actor_id="user",
            )
        with transactions.transaction():
            second_delete = service.delete_in_current_transaction(
                connection_id=CONNECTION_ID,
                origin=ORIGIN,
                actor_id="user",
            )

        self.assertFalse(first_delete.already_deleted)
        self.assertTrue(second_delete.already_deleted)
        self.assertEqual(transactions.calls, ["begin", "commit", "begin", "commit"])
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], CONNECTION_DELETED_EVENT_TYPE)
        self.assertEqual(events.appended[0]["payload"]["connection_id"], CONNECTION_ID)


CONNECTION_ID = "conn_0123456789abcdef0123456789abcdef"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
DIGEST = "sha256:" + "a" * 64
ORIGIN = ConnectionOrigin(surface="cli", authority="trusted_local_command")


def active_record() -> ConnectionRecord:
    return ConnectionRecord(
        connection_id=CONNECTION_ID,
        display_name="OpenAI personal",
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        declaring_plugin_id="ai.branespace.provider.openai",
        connection_type_digest=DIGEST,
        status=ConnectionStatus.ACTIVE,
        settings={},
        secret_refs={"api_key": "os:openai.personal"},
        created_at="2026-07-02T00:00:00.000Z",
        updated_at="2026-07-02T00:00:00.000Z",
    )


def deleted_record(record: ConnectionRecord) -> ConnectionRecord:
    return ConnectionRecord(
        connection_id=record.connection_id,
        display_name=record.display_name,
        connection_type_id=record.connection_type_id,
        declaring_plugin_id=record.declaring_plugin_id,
        connection_type_digest=record.connection_type_digest,
        status=ConnectionStatus.DELETED,
        settings=record.settings,
        secret_refs=record.secret_refs,
        created_at=record.created_at,
        updated_at="2026-07-02T00:00:02.000Z",
        deleted_at="2026-07-02T00:00:02.000Z",
    )


class FakeConnectionStore:
    def __init__(self) -> None:
        self.records: dict[str, ConnectionRecord] = {}
        self.defaults: dict[str, ConnectionDefaultRecord] = {}
        self.clock = (
            "2026-07-02T00:00:00.000Z",
            "2026-07-02T00:00:01.000Z",
            "2026-07-02T00:00:02.000Z",
            "2026-07-02T00:00:03.000Z",
        )
        self.clock_index = 0

    @classmethod
    def with_active_openai(cls) -> FakeConnectionStore:
        store = cls()
        store.records[CONNECTION_ID] = active_record()
        return store

    def create(self, **kwargs: Any) -> ConnectionRecord:
        record = ConnectionRecord(
            status=ConnectionStatus.ACTIVE,
            created_at=self.next_timestamp(),
            updated_at=self.clock[self.clock_index - 1],
            **kwargs,
        )
        self.records[record.connection_id] = record
        return record

    def update(self, **kwargs: Any) -> ConnectionRecord:
        existing = self.records[kwargs["connection_id"]]
        record = ConnectionRecord(
            status=existing.status,
            created_at=existing.created_at,
            updated_at=self.next_timestamp(),
            disabled_at=existing.disabled_at,
            deleted_at=existing.deleted_at,
            **kwargs,
        )
        self.records[record.connection_id] = record
        return record

    def mark_disabled(self, *, connection_id: str) -> ConnectionRecord:
        existing = self.records[connection_id]
        record = ConnectionRecord(
            connection_id=existing.connection_id,
            display_name=existing.display_name,
            connection_type_id=existing.connection_type_id,
            declaring_plugin_id=existing.declaring_plugin_id,
            connection_type_digest=existing.connection_type_digest,
            status=ConnectionStatus.DISABLED,
            settings=existing.settings,
            secret_refs=existing.secret_refs,
            created_at=existing.created_at,
            updated_at=self.next_timestamp(),
            disabled_at=self.clock[self.clock_index - 1],
            deleted_at=None,
        )
        self.records[connection_id] = record
        return record

    def mark_deleted(self, *, connection_id: str) -> ConnectionRecord:
        existing = self.records[connection_id]
        timestamp = self.next_timestamp()
        record = ConnectionRecord(
            connection_id=existing.connection_id,
            display_name=existing.display_name,
            connection_type_id=existing.connection_type_id,
            declaring_plugin_id=existing.declaring_plugin_id,
            connection_type_digest=existing.connection_type_digest,
            status=ConnectionStatus.DELETED,
            settings=existing.settings,
            secret_refs=existing.secret_refs,
            created_at=existing.created_at,
            updated_at=timestamp,
            disabled_at=existing.disabled_at,
            deleted_at=timestamp,
        )
        self.records[connection_id] = record
        return record

    def get(self, connection_id: str) -> ConnectionRecord | None:
        return self.records.get(connection_id)

    def list_records(self) -> tuple[ConnectionRecord, ...]:
        return tuple(sorted(self.records.values(), key=lambda record: record.connection_id))

    def set_global_default(
        self, *, connection_type_id: str, connection_id: str
    ) -> ConnectionDefaultRecord:
        record = ConnectionDefaultRecord(
            connection_type_id=connection_type_id,
            connection_id=connection_id,
            set_at=self.next_timestamp(),
        )
        self.defaults[connection_type_id] = record
        return record

    def get_global_default(self, connection_type_id: str) -> ConnectionDefaultRecord | None:
        return self.defaults.get(connection_type_id)

    def next_timestamp(self) -> str:
        value = self.clock[self.clock_index]
        self.clock_index += 1
        return value


class FakeEventAppender:
    def __init__(self) -> None:
        self.appended: list[dict[str, Any]] = []

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        self.appended.append(
            {
                "event_type": event_type,
                "actor_id": actor_id,
                "source": source,
                "payload": dict(payload),
            }
        )
        return Event(
            sequence=len(self.appended),
            id=f"event-{len(self.appended)}",
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=dict(payload),
            created_at="2026-07-02T00:00:00.000Z",
        )


class FakeTransactionManager:
    def __init__(self) -> None:
        self.calls: list[str] = []

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.calls.append("begin")
        try:
            yield
        except Exception:
            self.calls.append("rollback")
            raise
        self.calls.append("commit")


if __name__ == "__main__":
    unittest.main()
