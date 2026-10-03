from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from branespace.app.services.extensions.management.lifecycle.queries import plugin_list_entry
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginLifecycleValidationError,
    PluginManifest,
)
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry
from branespace.kernel.services.extensions.plugins.activation import (
    activation_statuses_from_events,
    manifest_contract_digest,
)
from branespace.kernel.services.extensions.plugins.lifecycle import PluginLifecycleService
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourcePluginDiscovery,
    SourcePluginRecord,
)


class PluginLifecycleSQLiteIntegrationTests(unittest.TestCase):
    def test_installed_activation_history_rejects_inactive_or_unmatched_latest_outcomes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection)
                service = PluginLifecycleService(
                    lifecycle=SQLitePluginLifecycleStore(connection),
                    events=events,
                    transactions=SQLiteUnitOfWork(connection),
                )
                catalog = source_catalog_with(plugin_id="ai.branespace.fixture.provider")
                source = catalog.records[0]
                installed = service.install_from_source_catalog(
                    plugin_id=source.manifest.id, source_catalog=catalog, actor_id=None
                )
                enabled = service.enable_plugin(plugin_id=installed.plugin_id, actor_id=None)
                payload = {
                    "plugin_id": installed.plugin_id,
                    "name": installed.name,
                    "version": installed.version,
                    "manifest_path": installed.manifest_path,
                    "manifest_digest": manifest_contract_digest(source.manifest),
                }
                events.append(
                    event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    actor_id=None,
                    source=PLUGIN_EVENT_SOURCE,
                    payload=payload,
                )
                statuses = activation_statuses_from_events(events.list_events())
                success = statuses[installed.plugin_id]

                def projected(record, outcomes):
                    return plugin_list_entry(
                        plugin_id=installed.plugin_id,
                        source_record=source,
                        lifecycle_record=record,
                        lifecycle_unavailable=False,
                        activation_statuses=outcomes,
                        runtime_loaded_plugin_ids=frozenset((installed.plugin_id,)),
                    ).installed_release_activated

                self.assertTrue(projected(enabled, statuses))
                for label, record, outcome in (
                    ("uninstalled", None, success),
                    ("installed", installed, success),
                    ("disabled", replace(enabled, state=PluginLifecycleState.DISABLED), success),
                    ("wrong plugin", enabled, replace(success, plugin_id="ai.branespace.other")),
                    ("wrong version", enabled, replace(success, version="0.2.0")),
                    ("wrong path", enabled, replace(success, manifest_path="/other/plugin.json")),
                    ("missing", enabled, None),
                ):
                    with self.subTest(label=label):
                        outcomes = {} if outcome is None else {installed.plugin_id: outcome}
                        self.assertFalse(projected(record, outcomes))

                events.append(
                    event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                    actor_id=None,
                    source=PLUGIN_EVENT_SOURCE,
                    payload={
                        **payload,
                        "failure_code": "activation_manifest_invalid",
                        "failure_detail": "fixture rejection",
                    },
                )
                self.assertFalse(
                    projected(enabled, activation_statuses_from_events(events.list_events()))
                )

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

    def test_exact_release_reinstall_preserves_row_and_appends_no_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                service = PluginLifecycleService(
                    lifecycle=store,
                    events=events,
                    transactions=SQLiteUnitOfWork(connection),
                )
                catalog = source_catalog_with(
                    plugin_id="ai.branespace.fixture.provider",
                    name="Fixture Provider",
                )
                first = service.install_from_source_catalog_with_outcome(
                    plugin_id="ai.branespace.fixture.provider",
                    source_catalog=catalog,
                    actor_id="user",
                )
                second = service.install_from_source_catalog_with_outcome(
                    plugin_id="ai.branespace.fixture.provider",
                    source_catalog=catalog,
                    actor_id="user",
                )
                persisted = store.get("ai.branespace.fixture.provider")
                event_types = tuple(event.event_type for event in events.list_events())

        self.assertTrue(second.already_installed)
        self.assertFalse(second.release_replaced)
        self.assertEqual(second.record, first.record)
        self.assertEqual(persisted, first.record)
        self.assertEqual(event_types, ("kernel.plugin.installed",))

    def test_release_replacement_from_enabled_is_atomic_and_preserves_install_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            plugin_id = "ai.branespace.fixture.provider"

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                service = PluginLifecycleService(
                    lifecycle=store,
                    events=events,
                    transactions=SQLiteUnitOfWork(connection),
                )
                installed = service.install_from_source_catalog(
                    plugin_id=plugin_id,
                    source_catalog=source_catalog_with(
                        plugin_id=plugin_id,
                        name="Fixture Provider",
                        version="0.1.0",
                    ),
                    actor_id="user",
                )
                enabled = service.enable_plugin(plugin_id=plugin_id, actor_id="user")

                outcome = service.install_from_source_catalog_with_outcome(
                    plugin_id=plugin_id,
                    source_catalog=source_catalog_with(
                        plugin_id=plugin_id,
                        name="Fixture Provider 0.1.1",
                        version="0.1.1",
                        source_root="/fixture/plugins-next",
                        manifest_path="/fixture/plugins-next/provider/plugin.json",
                    ),
                    actor_id="user",
                )
                persisted = store.get(plugin_id)
                replacement_event = events.list_events()[-1]

                explicitly_enabled = service.enable_plugin(plugin_id=plugin_id, actor_id="user")

        self.assertTrue(outcome.release_replaced)
        self.assertFalse(outcome.already_installed)
        self.assertEqual(outcome.record, persisted)
        self.assertEqual(persisted.state, PluginLifecycleState.INSTALLED)
        self.assertEqual(persisted.name, "Fixture Provider 0.1.1")
        self.assertEqual(persisted.version, "0.1.1")
        self.assertEqual(persisted.source_root, "/fixture/plugins-next")
        self.assertEqual(
            persisted.manifest_path,
            "/fixture/plugins-next/provider/plugin.json",
        )
        self.assertEqual(persisted.installed_at, installed.installed_at)
        self.assertGreater(persisted.updated_at, enabled.updated_at)
        self.assertEqual(replacement_event.event_type, "kernel.plugin.release.replaced")
        self.assertEqual(
            replacement_event.payload,
            {
                "plugin_id": plugin_id,
                "before": {
                    "plugin_id": plugin_id,
                    "name": "Fixture Provider",
                    "version": "0.1.0",
                    "source_root": "/fixture/plugins",
                    "manifest_path": "/fixture/plugins/provider/plugin.json",
                    "state": "enabled",
                },
                "after": {
                    "plugin_id": plugin_id,
                    "name": "Fixture Provider 0.1.1",
                    "version": "0.1.1",
                    "source_root": "/fixture/plugins-next",
                    "manifest_path": "/fixture/plugins-next/provider/plugin.json",
                    "state": "installed",
                },
            },
        )
        self.assertEqual(explicitly_enabled.state, PluginLifecycleState.ENABLED)

    def test_store_release_replacement_validates_every_input_and_requires_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                with self.assertRaisesRegex(
                    PluginLifecycleValidationError,
                    "plugin is not installed",
                ):
                    store.replace_release(
                        plugin_id="ai.branespace.fixture.missing",
                        name="Fixture",
                        version="0.1.1",
                        source_root="/fixture/plugins",
                        manifest_path="/fixture/plugins/missing/plugin.json",
                    )
                connection.rollback()

                original = store.install(
                    plugin_id="ai.branespace.fixture.provider",
                    name="Fixture Provider",
                    version="0.1.0",
                    source_root="/fixture/plugins",
                    manifest_path="/fixture/plugins/provider/plugin.json",
                )
                valid = {
                    "plugin_id": original.plugin_id,
                    "name": "Fixture Provider",
                    "version": "0.1.1",
                    "source_root": "/fixture/plugins",
                    "manifest_path": "/fixture/plugins/provider/plugin.json",
                }
                invalid_values = {
                    "plugin_id": "not dotted",
                    "name": " ",
                    "version": "next",
                    "source_root": "",
                    "manifest_path": " padded ",
                }
                for field_name, invalid_value in invalid_values.items():
                    with self.subTest(field_name=field_name):
                        arguments = dict(valid)
                        arguments[field_name] = invalid_value
                        with self.assertRaises(PluginLifecycleValidationError):
                            store.replace_release(**arguments)

                persisted = store.get(original.plugin_id)

        self.assertEqual(persisted, original)

    def test_release_replacement_rolls_back_when_event_append_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            plugin_id = "ai.branespace.fixture.provider"

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                setup_service = PluginLifecycleService(
                    lifecycle=store,
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )
                setup_service.install_from_source_catalog(
                    plugin_id=plugin_id,
                    source_catalog=source_catalog_with(plugin_id=plugin_id),
                    actor_id=None,
                )
                before = setup_service.enable_plugin(plugin_id=plugin_id, actor_id=None)
                replacing_service = PluginLifecycleService(
                    lifecycle=store,
                    events=FailingEventAppender(),
                    transactions=SQLiteUnitOfWork(connection),
                )

                with self.assertRaisesRegex(RuntimeError, "event append failed"):
                    replacing_service.install_from_source_catalog_with_outcome(
                        plugin_id=plugin_id,
                        source_catalog=source_catalog_with(
                            plugin_id=plugin_id,
                            version="0.1.1",
                        ),
                        actor_id=None,
                    )

                persisted = store.get(plugin_id)

        self.assertEqual(persisted, before)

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
                active_registry = ActiveCapabilityRegistry()

        self.assertEqual(rows, 1)
        self.assertEqual(active_registry.providers_for("fixture.echo"), ())


def source_catalog_with(
    *,
    plugin_id: str,
    name: str = "Fixture Plugin",
    version: str = "0.1.0",
    source_root: str = "/fixture/plugins",
    manifest_path: str | None = None,
    provides: tuple[str, ...] = (),
) -> SourcePluginDiscovery:
    source_dir = plugin_id.rsplit(".", 1)[-1]
    return SourcePluginDiscovery(
        records=(
            SourcePluginRecord(
                source_root=source_root,
                manifest_path=manifest_path or f"{source_root}/{source_dir}/plugin.json",
                manifest=plugin_manifest(
                    plugin_id=plugin_id,
                    name=name,
                    version=version,
                    provides=provides,
                ),
            ),
        )
    )


def plugin_manifest(
    *,
    plugin_id: str,
    name: str,
    version: str = "0.1.0",
    provides: tuple[str, ...] = (),
) -> PluginManifest:
    return PluginManifest.from_source_mapping(
        {
            "id": plugin_id,
            "name": name,
            "version": version,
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
            "migrations": [],
            "settings_schema": {},
        }
    )


class FailingEventAppender:
    def append(self, **_kwargs):
        raise RuntimeError("event append failed")


if __name__ == "__main__":
    unittest.main()
