from __future__ import annotations

import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.settings import (
    Setting,
    SettingsValidationError,
)
from branespace.kernel.services.substrate.settings.service import SettingsService


class SettingsServiceTests(unittest.TestCase):
    def test_typed_policy_and_selection_cannot_bypass_canonical_revision_custody(self) -> None:
        settings = FakeSettingsStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = SettingsService(settings=settings, events=events, transactions=transactions)
        for scope_type, scope_id, key in (
            ("capability_policy", "agent.run", "execution.v1"),
            ("capability_policy", "computer.execute", "run_delegated.v1"),
            ("app", "response_construction", "selection.v1"),
        ):
            coordinate = {"scope_type": scope_type, "scope_id": scope_id, "key": key}
            with self.subTest(coordinate=coordinate):
                with self.assertRaises(SettingsValidationError):
                    service.set(**coordinate, value={}, actor_id="local.node.operator")
                with self.assertRaises(SettingsValidationError):
                    service.get(**coordinate)
        self.assertEqual(transactions.calls, [])
        self.assertEqual(settings.saved_values, {})
        self.assertEqual(events.appended, [])

    def test_set_validates_persists_and_appends_event_in_one_transaction(self) -> None:
        settings = FakeSettingsStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = SettingsService(
            settings=settings,
            events=events,
            transactions=transactions,
        )

        setting = service.set(
            scope_type="global",
            scope_id="default",
            key="theme",
            value={"mode": "dark"},
            actor_id="system",
        )

        self.assertEqual(setting.value, {"mode": "dark"})
        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(settings.saved_values[("global", "default", "theme")], {"mode": "dark"})
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], "kernel.setting.set")
        self.assertEqual(events.appended[0]["actor_id"], "system")
        self.assertEqual(
            events.appended[0]["payload"],
            {
                "scope_type": "global",
                "scope_id": "default",
                "key": "theme",
                "value": {"mode": "dark"},
            },
        )

    def test_rejects_nested_raw_secret_before_opening_transaction(self) -> None:
        settings = FakeSettingsStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = SettingsService(
            settings=settings,
            events=events,
            transactions=transactions,
        )

        with self.assertRaises(SettingsValidationError):
            service.set(
                scope_type="plugin",
                scope_id="core.models.openai",
                key="provider",
                value={"auth": {"api_key": "sk-raw-secret"}},
                actor_id="system",
            )

        self.assertEqual(transactions.calls, [])
        self.assertEqual(settings.saved_values, {})
        self.assertEqual(events.appended, [])


class FakeSettingsStore:
    def __init__(self) -> None:
        self.saved_values: dict[tuple[str, str, str], Any] = {}

    def set_value(self, *, scope_type: str, scope_id: str, key: str, value: Any) -> None:
        self.saved_values[(scope_type, scope_id, key)] = value

    def get(self, *, scope_type: str, scope_id: str, key: str) -> Setting | None:
        value = self.saved_values.get((scope_type, scope_id, key))
        if value is None:
            return None
        return Setting(
            scope_type=scope_type,
            scope_id=scope_id,
            key=key,
            value=value,
            created_at="2026-06-06T00:00:00.000Z",
            updated_at="2026-06-06T00:00:00.000Z",
        )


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
            created_at="2026-06-06T00:00:00.000Z",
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
