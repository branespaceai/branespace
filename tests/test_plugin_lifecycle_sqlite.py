from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.plugins import PluginLifecycleState, PluginManifest
from branespace.kernel.services.capabilities.registry import CapabilityRegistry
from branespace.kernel.services.plugins.lifecycle import PluginLifecycleService
from branespace.kernel.services.plugins.source_catalog import (
    SourcePluginDiscovery,
    SourcePluginRecord,
)


class PluginLifecycleSQLiteIntegrationTests(unittest.TestCase):
    def test_install_enable_disable_round_trip_appends_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                service = PluginLifecycleService(
                    lifecycle=store,
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )
                catalog = source_catalog_with(
                    plugin_id="ai.branespace.fixture.provider",
                    name="Fixture Provider",
                )

                installed = service.install_from_source_catalog(
                    plugin_id="ai.branespace.fixture.provider",
                    source_catalog=catalog,
                    actor_id="user",
                )
                enabled = service.enable_plugin(
                    plugin_id=installed.plugin_id,
                    actor_id="user",
                )
                disabled = service.disable_plugin(
                    plugin_id=installed.plugin_id,
                    actor_id="user",
                )
                persisted = store.get(installed.plugin_id)
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(installed.state, PluginLifecycleState.INSTALLED)
        self.assertEqual(enabled.state, PluginLifecycleState.ENABLED)
        self.assertEqual(disabled.state, PluginLifecycleState.DISABLED)
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted.state, PluginLifecycleState.DISABLED)
        self.assertEqual(
            [event.event_type for event in events],
            [
                "kernel.plugin.installed",
                "kernel.plugin.enabled",
                "kernel.plugin.disabled",
            ],
        )

    def test_store_lists_records_in_plugin_id_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                store.install(
                    plugin_id="ai.branespace.z",
                    name="Z Plugin",
                    version="0.1.0",
                    source_root="/fixture/plugins",
                    manifest_path="/fixture/plugins/z/plugin.json",
                )
                store.install(
                    plugin_id="ai.branespace.a",
                    name="A Plugin",
                    version="0.1.0",
                    source_root="/fixture/plugins",
                    manifest_path="/fixture/plugins/a/plugin.json",
                )

                records = store.list_records()

        self.assertEqual(
            [record.plugin_id for record in records],
            ["ai.branespace.a", "ai.branespace.z"],
        )

    def test_source_manifest_capability_declarations_do_not_become_active_providers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                service = PluginLifecycleService(
                    lifecycle=store,
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )
                catalog = source_catalog_with(
                    plugin_id="ai.branespace.fixture.provider",
                    provides=("fixture.echo",),
                )

                service.install_from_source_catalog(
                    plugin_id="ai.branespace.fixture.provider",
                    source_catalog=catalog,
                    actor_id=None,
                )
                service.enable_plugin(
                    plugin_id="ai.branespace.fixture.provider",
                    actor_id=None,
                )

                rows = connection.execute("SELECT COUNT(*) FROM plugin_lifecycle").fetchone()[0]
                active_registry = CapabilityRegistry()

        self.assertEqual(rows, 1)
        self.assertEqual(active_registry.providers_for("fixture.echo"), ())


def source_catalog_with(
    *,
    plugin_id: str,
    name: str = "Fixture Plugin",
    provides: tuple[str, ...] = (),
) -> SourcePluginDiscovery:
    return SourcePluginDiscovery(
        records=(
            SourcePluginRecord(
                source_root="/fixture/plugins",
                manifest_path=f"/fixture/plugins/{plugin_id.rsplit('.', 1)[-1]}/plugin.json",
                manifest=plugin_manifest(plugin_id=plugin_id, name=name, provides=provides),
            ),
        )
    )


def plugin_manifest(
    *,
    plugin_id: str,
    name: str,
    provides: tuple[str, ...] = (),
) -> PluginManifest:
    return PluginManifest.from_source_mapping(
        {
            "id": plugin_id,
            "name": name,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {},
            "capabilities": {
                "provides": [
                    {"name": capability_name, "risk_class": "low"} for capability_name in provides
                ],
                "requires": [],
            },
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
