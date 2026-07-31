from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.migrations import (
    PLUGIN_MIGRATION_TABLE,
    PluginMigration,
    applied_plugin_migrations,
    connect_plugin_database,
    plugin_database_path,
    run_plugin_migrations,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from tests.support.substrate.cli import (
    LocalCliTestCase,
    install_lifecycle_record,
    lifecycle_records_and_event_types,
    sqlite_tables,
    write_manifest,
)


class BranespaceCliTests(LocalCliTestCase):
    def test_plugins_preflight_reports_eligible_and_skipped_durable_plugins(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            enabled_manifest = plugin_source_root / "fixture.enabled" / "plugin.json"
            installed_manifest = plugin_source_root / "fixture.installed" / "plugin.json"
            write_manifest(
                enabled_manifest,
                plugin_id="ai.branespace.fixture.enabled",
                name="Enabled Plugin",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            write_manifest(
                installed_manifest,
                plugin_id="ai.branespace.fixture.installed",
                name="Installed Plugin",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.enabled",
                name="Enabled Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(enabled_manifest),
            )
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.installed",
                name="Installed Plugin",
                source_root=str(plugin_source_root),
                manifest_path=str(installed_manifest),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Source manifests: 2 discovered, 0 invalid, 0 conflicts", stdout)
            self.assertIn("Lifecycle registry: 2 durable records", stdout)
            self.assertIn("Activation preflight: 1 eligible, 0 blocked, 1 skipped", stdout)
            self.assertIn("ai.branespace.fixture.enabled", stdout)
            self.assertIn("  name: Enabled Plugin", stdout)
            self.assertIn("  lifecycle_state: enabled", stdout)
            self.assertIn("  preflight: eligible", stdout)
            self.assertIn("  manifest_version: 0.1.0", stdout)
            self.assertIn(f"  manifest: {enabled_manifest}", stdout)
            self.assertIn("ai.branespace.fixture.installed", stdout)
            self.assertIn("  name: Installed Plugin", stdout)
            self.assertIn("  lifecycle_state: installed", stdout)
            self.assertIn("  preflight: skipped", stdout)

    def test_plugins_preflight_reports_blocked_enabled_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.blocked" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.blocked",
                name="Blocked Plugin",
                entrypoints={},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.blocked",
                name="Blocked Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activation preflight: 0 eligible, 1 blocked, 0 skipped", stdout)
            self.assertIn("ai.branespace.fixture.blocked", stdout)
            self.assertIn("  lifecycle_state: enabled", stdout)
            self.assertIn("  preflight: blocked", stdout)
            self.assertIn(f"  manifest: {manifest_path}", stdout)
            self.assertIn("  blockers:", stdout)
            self.assertIn(
                "    - activation_manifest_invalid: entrypoints must not be empty.", stdout
            )

    def test_plugins_preflight_reports_source_conflict_blocker(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            plugin_id = "ai.branespace.fixture.conflicted"
            first_manifest = plugin_source_root / "fixture.conflicted-a" / "plugin.json"
            second_manifest = plugin_source_root / "fixture.conflicted-b" / "plugin.json"
            write_manifest(
                first_manifest,
                plugin_id=plugin_id,
                name="Conflicted Plugin",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            write_manifest(
                second_manifest,
                plugin_id=plugin_id,
                name="Conflicted Plugin",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Conflicted Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(first_manifest),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Source manifests: 0 discovered, 0 invalid, 1 conflicts", stdout)
            self.assertIn(f"  conflict: {plugin_id}", stdout)
            self.assertIn(f"    - {first_manifest}", stdout)
            self.assertIn(f"    - {second_manifest}", stdout)
            self.assertIn("Activation preflight: 0 eligible, 1 blocked, 0 skipped", stdout)
            self.assertIn("  preflight: blocked", stdout)
            self.assertIn("    - source_manifest_conflict:", stdout)

    def test_plugins_preflight_reports_missing_database_without_initializing_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Source manifests: 1 discovered, 0 invalid, 0 conflicts", stdout)
            self.assertIn("Lifecycle registry: unavailable (database missing)", stdout)
            self.assertIn("Activation preflight: unavailable (database missing)", stdout)
            self.assertFalse(app_home.exists())

    def test_plugins_activate_appends_success_event_without_runtime_loading(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activated plugin: ai.branespace.fixture.provider", stdout)
            self.assertIn("runtime_loaded: no", stdout)
            self.assertFalse((app_home / "data" / "plugins").exists())
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.succeeded",))

    def test_plugins_activate_applies_declared_plugin_migrations_before_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/0001_init.sql",),
            )
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(
                """
                CREATE TABLE plugin_notes (
                    id TEXT PRIMARY KEY,
                    body TEXT NOT NULL
                );
                """,
                encoding="utf-8",
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activated plugin: ai.branespace.fixture.provider", stdout)
            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                tables = sqlite_tables(connection)
                migrations = applied_plugin_migrations(connection)
            self.assertEqual(tables, {PLUGIN_MIGRATION_TABLE, "plugin_notes"})
            self.assertEqual(len(migrations), 1)
            self.assertEqual(migrations[0].migration_path, "migrations/0001_init.sql")
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                ),
            )

            second_code, second_stdout, second_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn(
                "Plugin already activated: ai.branespace.fixture.provider",
                second_stdout,
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                self.assertEqual(len(applied_plugin_migrations(connection)), 1)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                ),
            )

            plugin_db_path.unlink()
            repair_code, repair_stdout, repair_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(repair_code, 0)
            self.assertEqual(repair_stderr, "")
            self.assertIn(
                "Plugin already activated: ai.branespace.fixture.provider",
                repair_stdout,
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                self.assertEqual(
                    sqlite_tables(connection),
                    {PLUGIN_MIGRATION_TABLE, "plugin_notes"},
                )
                self.assertEqual(len(applied_plugin_migrations(connection)), 1)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                    "kernel.plugin.migration.succeeded",
                ),
            )

    def test_plugins_activate_recovers_missing_success_fact_after_private_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            migration_sql = "CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/0001_init.sql",),
            )
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(migration_sql, encoding="utf-8")
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                applied_count = run_plugin_migrations(
                    connection,
                    plugin_id="ai.branespace.fixture.provider",
                    plugin_version="0.0.9",
                    manifest_digest="sha256:pre-event-crash",
                    migrations=(
                        PluginMigration(
                            migration_path="migrations/0001_init.sql",
                            sql=migration_sql,
                        ),
                    ),
                )
            self.assertEqual(applied_count, 1)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ())

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activated plugin: ai.branespace.fixture.provider", stdout)
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                ),
            )
            self.assertEqual(events[0].payload["applied_count"], 0)

            second_code, second_stdout, second_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn("Plugin already activated", second_stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                ),
            )


if __name__ == "__main__":
    unittest.main()
