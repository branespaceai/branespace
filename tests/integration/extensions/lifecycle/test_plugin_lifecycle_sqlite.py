from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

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
    def test_failed_uninstall_rolls_back_disablement_removal_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / "home")
            initialize_database(home)
            with closing(connect_database(database_path(home))) as db:
                events = SQLiteEventStore(db)
                store = SQLitePluginLifecycleStore(db)
                service = PluginLifecycleService(
                    lifecycle=store, events=events, transactions=SQLiteUnitOfWork(db)
                )
                source = source_catalog_with(plugin_id="ai.branespace.fixture.provider")
                plugin_id = source.records[0].manifest.id
                service.install_from_source_catalog(
                    plugin_id=plugin_id, source_catalog=source, actor_id=None
                )
                enabled = service.enable_plugin(plugin_id=plugin_id, actor_id=None)
                history = events.list_events()
                append = events.append

                def fail_removal_event(**kwargs):
                    if kwargs["event_type"] == "kernel.plugin.uninstalled":
                        raise RuntimeError("injected event write failure")
                    return append(**kwargs)

                with (
                    patch.object(events, "append", side_effect=fail_removal_event),
                    self.assertRaisesRegex(RuntimeError, "injected"),
                ):
                    service.uninstall_plugin(plugin_id=plugin_id, actor_id=None)
                self.assertEqual(store.get(plugin_id), enabled)
                self.assertEqual(events.list_events(), history)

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


class PluginActivationCurrentProjectionTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.home = ensure_home(Path(self.directory) / ".branespace")
        initialize_database(self.home)
        self.connection = self.enterContext(closing(connect_database(database_path(self.home))))
        self.lifecycle = SQLitePluginLifecycleStore(self.connection)
        self.events = SQLiteEventStore(self.connection)
        self.plugin_id = "ai.branespace.current"
        self.lifecycle.install(
            plugin_id=self.plugin_id,
            name="Current",
            version="1.0.0",
            source_root="/fixture",
            manifest_path="/fixture/plugin.json",
        )

    def append(self, *, plugin_id=None, event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE):
        return self.events.append(
            event_type=event_type,
            source=PLUGIN_EVENT_SOURCE,
            actor_id=None,
            payload={
                "plugin_id": plugin_id or self.plugin_id,
                "name": "Current",
                "version": "1.0.0",
                "manifest_path": "/fixture/plugin.json",
                "manifest_digest": "sha256:" + "a" * 64,
            },
        )

    def test_cold_current_read_is_one_query_at_thousand_history_entries(self):
        with SQLiteUnitOfWork(self.connection).transaction():
            for _ in range(1000):
                latest = self.append()
        with closing(connect_database(database_path(self.home))) as cold:
            queries = []
            cold.set_trace_callback(queries.append)
            with patch.object(
                SQLiteEventStore,
                "list_events_by_type",
                side_effect=AssertionError("history replay"),
            ):
                facts = SQLitePluginLifecycleStore(cold).current_activation_facts(
                    plugin_ids=(self.plugin_id,)
                )
            self.assertEqual(len(queries), 1)
            self.assertEqual(len(facts), 1)
            self.assertEqual(facts[0].activation_event, latest)
            plan = cold.execute("EXPLAIN QUERY PLAN " + queries[0]).fetchall()
            self.assertTrue(any("SEARCH e USING INDEX" in row[3] for row in plan))
            self.assertFalse(any("SCAN e" in row[3] for row in plan))

    def test_incomplete_or_wrong_current_coordinates_fail_closed_without_repair(self):
        latest = self.append()
        with SQLiteUnitOfWork(self.connection).transaction():
            other = self.append(plugin_id="ai.branespace.other")
        cases = (
            ("activation_projection_complete=0", ()),
            ("activation_event_sequence=?", (latest.sequence + 10,)),
            ("activation_event_id=?, activation_event_sequence=?", (other.id, other.sequence)),
        )
        for statement, parameters in cases:
            with self.subTest(statement=statement):
                self.connection.execute("SAVEPOINT corrupt_projection")
                try:
                    self.connection.execute("UPDATE plugin_lifecycle SET " + statement, parameters)
                    with (
                        patch.object(
                            SQLiteEventStore,
                            "list_events_by_type",
                            side_effect=AssertionError("repair"),
                        ),
                        self.assertRaises(PluginLifecycleValidationError),
                    ):
                        self.lifecycle.current_activation_facts()
                finally:
                    self.connection.execute("ROLLBACK TO SAVEPOINT corrupt_projection")
                    self.connection.execute("RELEASE SAVEPOINT corrupt_projection")
        self.assertEqual(self.lifecycle.current_activation_facts()[0].activation_event, latest)

    def test_backfill_cannot_restore_activation_from_an_uninstalled_release(self):
        from branespace.data_layer.sqlite.extensions.plugins.store import (
            complete_activation_projection,
        )

        self.append()
        service = PluginLifecycleService(
            lifecycle=self.lifecycle,
            events=self.events,
            transactions=SQLiteUnitOfWork(self.connection),
        )
        previous = service.uninstall_plugin(plugin_id=self.plugin_id, actor_id=None)
        self.lifecycle.install(
            plugin_id=previous.plugin_id,
            name=previous.name,
            version=previous.version,
            source_root=previous.source_root,
            manifest_path=previous.manifest_path,
        )
        self.connection.execute("UPDATE plugin_lifecycle SET activation_projection_complete=0")
        complete_activation_projection(self.connection)
        self.assertIsNone(self.lifecycle.current_activation_facts()[0].activation_event)

    def test_explicit_backfill_restores_latest_failure_and_marks_complete_atomically(self):
        from branespace.data_layer.sqlite.extensions.plugins.store import (
            complete_activation_projection,
        )

        self.append()
        event = self.append(event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)
        self.connection.execute(
            "UPDATE plugin_lifecycle SET activation_event_id=NULL, "
            "activation_event_sequence=0, activation_projection_complete=0"
        )
        with (
            patch.object(
                SQLiteEventStore, "list_events_by_type", side_effect=LookupError("unavailable")
            ),
            self.assertRaises(LookupError),
        ):
            complete_activation_projection(self.connection)
        with self.assertRaises(PluginLifecycleValidationError):
            self.lifecycle.current_activation_facts()
        complete_activation_projection(self.connection)
        self.assertEqual(self.lifecycle.current_activation_facts()[0].activation_event, event)
        with patch.object(
            SQLiteEventStore, "list_events_by_type", side_effect=AssertionError("repeated backfill")
        ):
            complete_activation_projection(self.connection)

    def test_all_adapter_decoders_enforce_the_same_exact_evidence(self):
        import hashlib
        from importlib import import_module

        from branespace.data_layer.sqlite.extensions.plugins.store import activation_facts_query

        event = self.append()
        query, parameters = activation_facts_query(plugin_ids=(self.plugin_id,))
        record = dict(self.connection.execute(query, parameters).fetchone())
        record["plugin_key"] = hashlib.sha256(self.plugin_id.encode("utf-8")).digest()
        for dialect in ("sqlite", "postgresql", "oracle", "mysql", "sqlserver"):
            module = import_module(
                "branespace.data_layer."
                + dialect
                + ".extensions.plugins"
                + (".store" if dialect == "sqlite" else "")
            )
            with self.subTest(dialect=dialect):
                facts = module.decode_activation_facts((record,), plugin_ids=(self.plugin_id,))
                self.assertEqual(facts[0].activation_event, event)
                for field, value in (
                    ("activation_projection_complete", 0),
                    ("activation_event_sequence", event.sequence + 1),
                    ("activation_e_source", "fixture.foreign"),
                    ("activation_e_id", None),
                ):
                    with (
                        self.subTest(field=field),
                        self.assertRaises(PluginLifecycleValidationError),
                    ):
                        module.decode_activation_facts((record | {field: value},))
                with self.assertRaises(PluginLifecycleValidationError):
                    module.decode_activation_facts((record, record))
                with self.assertRaises(PluginLifecycleValidationError):
                    module.decode_activation_facts((record,), plugin_ids=("ai.branespace.other",))

    def test_caught_unknown_savepoint_rollback_cannot_commit_stale_activation(self):
        import sqlite3

        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        initial = self.append()

        class FailedSavepointRollback:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, statement, *args, **kwargs):
                if statement == "ROLLBACK TO SAVEPOINT recipient_rejection_append":
                    raise sqlite3.OperationalError("injected rollback dispatch failure")
                return self.connection.execute(statement, *args, **kwargs)

        failed = FailedSavepointRollback(self.connection)
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            SQLiteUnitOfWork(failed).transaction(),
            patch(
                "branespace.data_layer.sqlite.substrate.events.store.project_activation_event",
                side_effect=LookupError("projection failure"),
            ),
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
        ):
            SQLiteEventStore(failed).append(
                event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload=dict(initial.payload),
            )
        with self.assertRaises(sqlite3.ProgrammingError):
            self.connection.execute("SELECT 1")
        with closing(connect_database(database_path(self.home))) as reopened:
            canonical = SQLiteEventStore(reopened).list_events_by_type(
                event_types=(
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                )
            )
            self.assertEqual(canonical, (initial,))
            self.assertEqual(
                SQLitePluginLifecycleStore(reopened).current_activation_facts()[0].activation_event,
                initial,
            )

    def test_failed_disposal_cannot_restore_connection_only_event_store_sql(self):
        import sqlite3

        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        )

        initial = self.append()

        class FailedDisposal(sqlite3.Connection):
            close_attempts = 0
            override_authorizer_calls = 0

            def execute(self, statement, *args, **kwargs):
                if statement == "ROLLBACK TO SAVEPOINT recipient_rejection_append":
                    raise sqlite3.OperationalError("rollback dispatch unavailable")
                return super().execute(statement, *args, **kwargs)

            def set_authorizer(self, *_args):
                self.override_authorizer_calls += 1

            def close(self):
                self.close_attempts += 1
                raise sqlite3.OperationalError("disposal unavailable")

        failed = sqlite3.connect(
            database_path(self.home), factory=FailedDisposal, isolation_level=None
        )
        failed.row_factory = sqlite3.Row
        # Retiring the handle must invalidate statements already in SQLite's cache.
        failed.execute("BEGIN IMMEDIATE")
        failed.execute("COMMIT")
        failed.execute("SELECT 1")
        failed.execute("PRAGMA database_list")
        try:
            with (
                self.assertRaises(
                    (TransactionCommitOutcomeUnknownError, TransactionRollbackOutcomeUnknownError)
                ),
                SQLiteUnitOfWork(failed).transaction(),
                patch(
                    "branespace.data_layer.sqlite.substrate.events.store.project_activation_event",
                    side_effect=LookupError("projection failure"),
                ),
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
            ):
                SQLiteEventStore(failed).append(
                    event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                    source=PLUGIN_EVENT_SOURCE,
                    actor_id=None,
                    payload=dict(initial.payload),
                )
            self.assertEqual(failed.close_attempts, 1)
            self.assertEqual(failed.override_authorizer_calls, 0)
            for statement in ("COMMIT", "SELECT 1", "PRAGMA database_list"):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.DatabaseError):
                    failed.execute(statement)
        finally:
            sqlite3.Connection.close(failed)
        with closing(connect_database(database_path(self.home))) as reopened:
            self.assertEqual(SQLiteEventStore(reopened).head_sequence(), initial.sequence)
            self.assertEqual(
                SQLitePluginLifecycleStore(reopened).current_activation_facts()[0].activation_event,
                initial,
            )

    def test_nonadvancing_projection_rolls_back_canonical_append(self):
        latest = self.append()
        self.connection.execute(
            "UPDATE plugin_lifecycle SET activation_event_sequence=?", (latest.sequence + 1000000,)
        )
        before = self.events.head_sequence()
        with self.assertRaisesRegex(PluginLifecycleValidationError, "did not advance"):
            self.append()
        self.assertEqual(self.events.head_sequence(), before)
        with self.assertRaises(PluginLifecycleValidationError):
            self.lifecycle.current_activation_facts()


class FailingEventAppender:
    def append(self, **_kwargs):
        raise RuntimeError("event append failed")


if __name__ == "__main__":
    unittest.main()
