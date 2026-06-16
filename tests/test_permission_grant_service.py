from __future__ import annotations

import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from branespace.kernel.domain.events import Event
from branespace.kernel.domain.permissions import (
    PermissionGrantRecord,
    PermissionValidationError,
    RiskClass,
)
from branespace.kernel.services.permissions.grants import PermissionGrantService


class PermissionGrantServiceTests(unittest.TestCase):
    def test_grant_persists_and_appends_event_once(self) -> None:
        store = FakePermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )

        granted = service.grant(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="user",
        )
        granted_again = service.grant(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="user",
        )

        self.assertEqual(granted_again, granted)
        self.assertEqual(transactions.calls, ["begin", "commit", "begin", "commit"])
        self.assertEqual(len(store.records), 1)
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], "kernel.permission.granted")
        self.assertEqual(events.appended[0]["source"], "kernel.permissions")
        self.assertEqual(
            events.appended[0]["payload"],
            {
                "caller_plugin_id": "core.chat",
                "capability_name": "filesystem.write",
                "risk_class": "high",
            },
        )

    def test_invalid_grant_is_rejected_before_transaction(self) -> None:
        store = FakePermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )

        with self.assertRaises(PermissionValidationError):
            service.grant(
                caller_plugin_id=" core.chat ",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
                actor_id="user",
            )

        self.assertEqual(transactions.calls, [])
        self.assertEqual(events.appended, [])
        self.assertEqual(store.records, {})


class FakePermissionGrantStore:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str, RiskClass], PermissionGrantRecord] = {}

    def grant(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        granted_by: str | None,
    ) -> PermissionGrantRecord:
        record = PermissionGrantRecord(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            granted_by=granted_by,
            granted_at="2026-06-16T00:00:00.000Z",
        )
        self.records[(caller_plugin_id, capability_name, risk_class)] = record
        return record

    def get(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
    ) -> PermissionGrantRecord | None:
        return self.records.get((caller_plugin_id, capability_name, risk_class))

    def list_grants(self) -> tuple[PermissionGrantRecord, ...]:
        return tuple(self.records[key] for key in sorted(self.records))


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
            created_at="2026-06-16T00:00:00.000Z",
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
        else:
            self.calls.append("commit")


if __name__ == "__main__":
    unittest.main()
