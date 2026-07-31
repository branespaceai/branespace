from __future__ import annotations

import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from branespace.kernel.domain.governance.permissions import (
    PermissionGrantRecord,
    PermissionGrantStatus,
    PermissionValidationError,
    RiskClass,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.permissions.grants import PermissionGrantService


class PermissionGrantRecordDomainTests(unittest.TestCase):
    def test_active_grant_record_rejects_revoke_metadata(self) -> None:
        for revoke_metadata in (
            {"revoked_by": "revoke-user"},
            {"revoked_at": "2026-06-16T00:00:01.000Z"},
        ):
            with (
                self.subTest(revoke_metadata=revoke_metadata),
                self.assertRaises(PermissionValidationError),
            ):
                PermissionGrantRecord(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    granted_by="grant-user",
                    granted_at="2026-06-16T00:00:00.000Z",
                    status=PermissionGrantStatus.ACTIVE,
                    **revoke_metadata,
                )

    def test_revoked_grant_record_requires_revoked_at(self) -> None:
        with self.assertRaises(PermissionValidationError):
            PermissionGrantRecord(
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
                granted_by="grant-user",
                granted_at="2026-06-16T00:00:00.000Z",
                status=PermissionGrantStatus.REVOKED,
                revoked_by="revoke-user",
                revoked_at=None,
            )

    def test_revoked_grant_record_to_grant_fails(self) -> None:
        record = PermissionGrantRecord(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            granted_by="grant-user",
            granted_at="2026-06-16T00:00:00.000Z",
            status=PermissionGrantStatus.REVOKED,
            revoked_by="revoke-user",
            revoked_at="2026-06-16T00:00:01.000Z",
        )

        with self.assertRaises(PermissionValidationError):
            record.to_grant()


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

    def test_revoke_active_grant_appends_revoked_event_once(self) -> None:
        store = FakePermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )

        service.grant(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="grant-user",
        )
        first = service.revoke(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="revoke-user",
        )
        second = service.revoke(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="revoke-user",
        )

        self.assertTrue(first.grant_found)
        self.assertFalse(first.already_revoked)
        self.assertIsNotNone(first.record)
        self.assertIs(first.record.status, PermissionGrantStatus.REVOKED)
        self.assertEqual(first.record.revoked_by, "revoke-user")
        self.assertEqual(first.record.revoked_at, "2026-06-16T00:00:01.000Z")
        self.assertTrue(second.grant_found)
        self.assertTrue(second.already_revoked)
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            ["kernel.permission.granted", "kernel.permission.revoked"],
        )
        self.assertEqual(
            events.appended[-1]["payload"],
            {
                "caller_plugin_id": "core.chat",
                "capability_name": "filesystem.write",
                "risk_class": "high",
            },
        )

    def test_revoke_missing_grant_is_idempotent_noop(self) -> None:
        store = FakePermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )

        result = service.revoke(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="revoke-user",
        )

        self.assertFalse(result.grant_found)
        self.assertTrue(result.already_revoked)
        self.assertIsNone(result.record)
        self.assertEqual(events.appended, [])
        self.assertEqual(store.records, {})

    def test_grant_reactivates_revoked_grant_and_appends_new_grant_event(self) -> None:
        store = FakePermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )

        original = service.grant(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="grant-user",
        )
        service.revoke(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="revoke-user",
        )
        reactivated = service.grant(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="grant-user-2",
        )

        self.assertEqual(original.granted_at, "2026-06-16T00:00:00.000Z")
        self.assertIs(reactivated.status, PermissionGrantStatus.ACTIVE)
        self.assertEqual(reactivated.granted_by, "grant-user-2")
        self.assertEqual(reactivated.granted_at, "2026-06-16T00:00:02.000Z")
        self.assertIsNone(reactivated.revoked_by)
        self.assertIsNone(reactivated.revoked_at)
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            [
                "kernel.permission.granted",
                "kernel.permission.revoked",
                "kernel.permission.granted",
            ],
        )


class FakePermissionGrantStore:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str, RiskClass], PermissionGrantRecord] = {}
        self.clock = (
            "2026-06-16T00:00:00.000Z",
            "2026-06-16T00:00:01.000Z",
            "2026-06-16T00:00:02.000Z",
        )
        self.clock_index = 0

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
            granted_at=self.next_timestamp(),
            status=PermissionGrantStatus.ACTIVE,
            revoked_by=None,
            revoked_at=None,
        )
        self.records[(caller_plugin_id, capability_name, risk_class)] = record
        return record

    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        revoked_by: str | None,
    ) -> PermissionGrantRecord:
        key = (caller_plugin_id, capability_name, risk_class)
        existing = self.records[key]
        record = PermissionGrantRecord(
            caller_plugin_id=existing.caller_plugin_id,
            capability_name=existing.capability_name,
            risk_class=existing.risk_class,
            granted_by=existing.granted_by,
            granted_at=existing.granted_at,
            status=PermissionGrantStatus.REVOKED,
            revoked_by=revoked_by,
            revoked_at=self.next_timestamp(),
        )
        self.records[key] = record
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

    def list_active_grants(self) -> tuple[PermissionGrantRecord, ...]:
        return tuple(
            record for record in self.list_grants() if record.status is PermissionGrantStatus.ACTIVE
        )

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
