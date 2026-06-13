from __future__ import annotations

import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from branespace.kernel.domain.events import Event
from branespace.kernel.domain.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginLifecycleValidationError,
    PluginManifest,
)
from branespace.kernel.services.plugins.lifecycle import PluginLifecycleService
from branespace.kernel.services.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
    SourcePluginDiscovery,
    SourcePluginRecord,
)


class PluginLifecycleServiceTests(unittest.TestCase):
    def test_install_from_source_catalog_persists_and_appends_event_once(self) -> None:
        store = FakePluginLifecycleStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PluginLifecycleService(
            lifecycle=store,
            events=events,
            transactions=transactions,
        )
        catalog = source_catalog_with(
            plugin_id="ai.branespace.fixture.provider",
            name="Fixture Provider",
            version="0.1.0",
        )

        installed = service.install_from_source_catalog(
            plugin_id="ai.branespace.fixture.provider",
            source_catalog=catalog,
            actor_id="user",
        )
        installed_again = service.install_from_source_catalog(
            plugin_id="ai.branespace.fixture.provider",
            source_catalog=catalog,
            actor_id="user",
        )

        self.assertEqual(installed.plugin_id, "ai.branespace.fixture.provider")
        self.assertEqual(installed.name, "Fixture Provider")
        self.assertEqual(installed.version, "0.1.0")
        self.assertEqual(installed.state, PluginLifecycleState.INSTALLED)
        self.assertEqual(installed_again, installed)
        self.assertEqual(transactions.calls, ["begin", "commit", "begin", "commit"])
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], "kernel.plugin.installed")
        self.assertEqual(events.appended[0]["source"], "kernel.plugins")
        self.assertEqual(
            events.appended[0]["payload"],
            {
                "plugin_id": "ai.branespace.fixture.provider",
                "name": "Fixture Provider",
                "version": "0.1.0",
                "state": "installed",
                "source_root": "/fixture/plugins",
                "manifest_path": "/fixture/plugins/fixture.provider/plugin.json",
            },
        )

    def test_enable_and_disable_installed_plugin_append_state_events(self) -> None:
        store = FakePluginLifecycleStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PluginLifecycleService(
            lifecycle=store,
            events=events,
            transactions=transactions,
        )
        catalog = source_catalog_with(plugin_id="ai.branespace.fixture.provider")
        service.install_from_source_catalog(
            plugin_id="ai.branespace.fixture.provider",
            source_catalog=catalog,
            actor_id=None,
        )
        events.appended.clear()
        transactions.calls.clear()

        enabled = service.enable_plugin(
            plugin_id="ai.branespace.fixture.provider",
            actor_id="user",
        )
        disabled = service.disable_plugin(
            plugin_id="ai.branespace.fixture.provider",
            actor_id="user",
        )
        enabled_again = service.enable_plugin(
            plugin_id="ai.branespace.fixture.provider",
            actor_id="user",
        )

        self.assertEqual(enabled.state, PluginLifecycleState.ENABLED)
        self.assertEqual(disabled.state, PluginLifecycleState.DISABLED)
        self.assertEqual(enabled_again.state, PluginLifecycleState.ENABLED)
        self.assertEqual(
            transactions.calls, ["begin", "commit", "begin", "commit", "begin", "commit"]
        )
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            [
                "kernel.plugin.enabled",
                "kernel.plugin.disabled",
                "kernel.plugin.enabled",
            ],
        )
        self.assertEqual(
            [event["payload"] for event in events.appended],
            [
                {
                    "plugin_id": "ai.branespace.fixture.provider",
                    "from_state": "installed",
                    "to_state": "enabled",
                },
                {
                    "plugin_id": "ai.branespace.fixture.provider",
                    "from_state": "enabled",
                    "to_state": "disabled",
                },
                {
                    "plugin_id": "ai.branespace.fixture.provider",
                    "from_state": "disabled",
                    "to_state": "enabled",
                },
            ],
        )

    def test_enable_and_disable_are_idempotent_when_state_already_matches(self) -> None:
        store = FakePluginLifecycleStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PluginLifecycleService(
            lifecycle=store,
            events=events,
            transactions=transactions,
        )
        catalog = source_catalog_with(plugin_id="ai.branespace.fixture.provider")
        service.install_from_source_catalog(
            plugin_id="ai.branespace.fixture.provider",
            source_catalog=catalog,
            actor_id=None,
        )
        service.enable_plugin(plugin_id="ai.branespace.fixture.provider", actor_id=None)
        events.appended.clear()
        transactions.calls.clear()

        enabled = service.enable_plugin(plugin_id="ai.branespace.fixture.provider", actor_id=None)
        disabled = service.disable_plugin(plugin_id="ai.branespace.fixture.provider", actor_id=None)
        disabled_again = service.disable_plugin(
            plugin_id="ai.branespace.fixture.provider",
            actor_id=None,
        )

        self.assertEqual(enabled.state, PluginLifecycleState.ENABLED)
        self.assertEqual(disabled.state, PluginLifecycleState.DISABLED)
        self.assertEqual(disabled_again.state, PluginLifecycleState.DISABLED)
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            ["kernel.plugin.disabled"],
        )

    def test_install_rejects_unclean_source_catalog_before_transaction(self) -> None:
        store = FakePluginLifecycleStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PluginLifecycleService(
            lifecycle=store,
            events=events,
            transactions=transactions,
        )
        catalog = SourcePluginDiscovery(
            errors=(
                SourceManifestError(
                    source_root="/fixture/plugins",
                    manifest_path="/fixture/plugins/broken/plugin.json",
                    message="invalid manifest",
                ),
            )
        )

        with self.assertRaisesRegex(PluginLifecycleValidationError, "source catalog has errors"):
            service.install_from_source_catalog(
                plugin_id="ai.branespace.fixture.provider",
                source_catalog=catalog,
                actor_id=None,
            )

        self.assertEqual(transactions.calls, [])
        self.assertEqual(events.appended, [])
        self.assertEqual(store.records, {})

    def test_install_rejects_conflicted_source_catalog_before_transaction(self) -> None:
        store = FakePluginLifecycleStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PluginLifecycleService(
            lifecycle=store,
            events=events,
            transactions=transactions,
        )
        catalog = SourcePluginDiscovery(
            conflicts=(
                SourceManifestConflict(
                    canonical_id="ai.branespace.fixture.provider",
                    manifest_paths=(
                        "/fixture/a/plugin.json",
                        "/fixture/b/plugin.json",
                    ),
                ),
            )
        )

        with self.assertRaisesRegex(PluginLifecycleValidationError, "source catalog has conflicts"):
            service.install_from_source_catalog(
                plugin_id="ai.branespace.fixture.provider",
                source_catalog=catalog,
                actor_id=None,
            )

        self.assertEqual(transactions.calls, [])
        self.assertEqual(events.appended, [])

    def test_enable_missing_plugin_rolls_back_without_event(self) -> None:
        store = FakePluginLifecycleStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PluginLifecycleService(
            lifecycle=store,
            events=events,
            transactions=transactions,
        )

        with self.assertRaisesRegex(PluginLifecycleValidationError, "plugin is not installed"):
            service.enable_plugin(plugin_id="ai.branespace.fixture.missing", actor_id="user")

        self.assertEqual(transactions.calls, ["begin", "rollback"])
        self.assertEqual(events.appended, [])


class FakePluginLifecycleStore:
    def __init__(self) -> None:
        self.records: dict[str, PluginLifecycleRecord] = {}

    def install(
        self,
        *,
        plugin_id: str,
        name: str,
        version: str,
        source_root: str,
        manifest_path: str,
    ) -> PluginLifecycleRecord:
        record = PluginLifecycleRecord(
            plugin_id=plugin_id,
            name=name,
            version=version,
            state=PluginLifecycleState.INSTALLED,
            source_root=source_root,
            manifest_path=manifest_path,
            installed_at="2026-06-13T00:00:00.000Z",
            updated_at="2026-06-13T00:00:00.000Z",
        )
        self.records[plugin_id] = record
        return record

    def get(self, plugin_id: str) -> PluginLifecycleRecord | None:
        return self.records.get(plugin_id)

    def update_state(
        self,
        *,
        plugin_id: str,
        state: PluginLifecycleState,
    ) -> PluginLifecycleRecord:
        record = self.records[plugin_id]
        updated = PluginLifecycleRecord(
            plugin_id=record.plugin_id,
            name=record.name,
            version=record.version,
            state=state,
            source_root=record.source_root,
            manifest_path=record.manifest_path,
            installed_at=record.installed_at,
            updated_at="2026-06-13T00:00:01.000Z",
        )
        self.records[plugin_id] = updated
        return updated

    def list_records(self) -> tuple[PluginLifecycleRecord, ...]:
        return tuple(self.records[plugin_id] for plugin_id in sorted(self.records))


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
            created_at="2026-06-13T00:00:00.000Z",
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


def source_catalog_with(
    *,
    plugin_id: str,
    name: str = "Fixture Plugin",
    version: str = "0.1.0",
) -> SourcePluginDiscovery:
    source_dir = plugin_id.removeprefix("ai.branespace.")
    return SourcePluginDiscovery(
        records=(
            SourcePluginRecord(
                source_root="/fixture/plugins",
                manifest_path=f"/fixture/plugins/{source_dir}/plugin.json",
                manifest=plugin_manifest(plugin_id=plugin_id, name=name, version=version),
            ),
        )
    )


def plugin_manifest(*, plugin_id: str, name: str, version: str) -> PluginManifest:
    return PluginManifest.from_source_mapping(
        {
            "id": plugin_id,
            "name": name,
            "version": version,
            "type": "feature",
            "entrypoints": {},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "permissions": [],
            "migrations": [],
            "settings_schema": {},
        }
    )


if __name__ == "__main__":
    unittest.main()
