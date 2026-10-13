from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from json import dumps, loads
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PLUGIN_MIGRATION_TABLE,
    PluginMigration,
    applied_plugin_migrations,
    connect_plugin_database,
    plugin_database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from tests.support.substrate.cli import (
    LocalCliTestCase,
    install_lifecycle_record,
    lifecycle_records_and_event_types,
    sqlite_tables,
    write_manifest,
)


class BranespaceCliTests(LocalCliTestCase):
    def test_plugins_activate_rejects_cross_plugin_private_database_symlink(self) -> None:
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
                "CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);",
                encoding="utf-8",
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(manifest_path.resolve()),
            )
            selected_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            other_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.other",
            )
            with closing(connect_plugin_database(other_path)):
                pass
            selected_path.parent.mkdir(parents=True)
            selected_path.symlink_to(other_path)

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

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("failure_code: activation_migration_phase_failed", stdout)
            self.assertIn("symbolic link", stdout)
            with closing(connect_plugin_database(other_path)) as connection:
                self.assertEqual(sqlite_tables(connection), set())
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.failed",
                    "kernel.plugin.activation.failed",
                ),
            )

    def test_plugins_activate_rejects_runtime_drift_before_missing_database_repair(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            runtime_path = manifest_path.parent / "fixture_runtime.py"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/0001_init.sql",),
            )
            manifest_value = loads(manifest_path.read_text(encoding="utf-8"))
            manifest_value["runtime_artifacts"] = ["fixture_runtime.py"]
            manifest_path.write_text(dumps(manifest_value), encoding="utf-8")
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(
                "CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);",
                encoding="utf-8",
            )
            runtime_path.write_text("RUNTIME_REVISION = 'first'\n", encoding="utf-8")
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(manifest_path.resolve()),
            )
            first_code, _, first_stderr = self.run_cli(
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
            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")

            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            plugin_db_path.unlink()
            runtime_path.write_text("RUNTIME_REVISION = 'drifted'\n", encoding="utf-8")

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

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("failure_code: activation_runtime_artifact_drift", stdout)
            self.assertFalse(plugin_db_path.exists())
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                    "kernel.plugin.activation.failed",
                ),
            )

    def test_plugins_activate_revalidates_current_migration_ledger_and_denies_drift(
        self,
    ) -> None:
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
                "CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);",
                encoding="utf-8",
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(manifest_path.resolve()),
            )
            first_code, _, first_stderr = self.run_cli(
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
            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")

            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                connection.execute(
                    f"UPDATE {PLUGIN_MIGRATION_TABLE} SET checksum = ? WHERE migration_path = ?",
                    ("tampered", "migrations/0001_init.sql"),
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

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin activation failed: ai.branespace.fixture.provider", stdout)
            self.assertIn("failure_code: activation_migration_phase_failed", stdout)
            self.assertIn("checksum mismatch", stdout)
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                migrations = applied_plugin_migrations(connection)
            self.assertEqual(len(migrations), 1)
            self.assertEqual(migrations[0].checksum, "tampered")
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                    "kernel.plugin.migration.failed",
                    "kernel.plugin.activation.failed",
                ),
            )

            expected_checksum = PluginMigration(
                migration_path="migrations/0001_init.sql",
                sql="CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);",
            ).checksum
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                connection.execute(
                    f"UPDATE {PLUGIN_MIGRATION_TABLE} SET checksum = ? WHERE migration_path = ?",
                    (expected_checksum, "migrations/0001_init.sql"),
                )

            reconcile_code, reconcile_stdout, reconcile_stderr = self.run_cli(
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

            self.assertEqual(reconcile_code, 0)
            self.assertEqual(reconcile_stderr, "")
            self.assertIn("Activated plugin: ai.branespace.fixture.provider", reconcile_stdout)
            with closing(connect_database(database_path(app_home))) as connection:
                events = tuple(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.source == "kernel.plugins"
                )
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                    "kernel.plugin.migration.failed",
                    "kernel.plugin.activation.failed",
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                ),
            )
            self.assertEqual(events[-2].payload["applied_count"], 0)

    def test_plugins_activate_failed_plugin_migration_rolls_back_and_records_failures(
        self,
    ) -> None:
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
                CREATE TABLE plugin_partial (id TEXT PRIMARY KEY);
                INSERT INTO missing_table (id) VALUES ('x');
                """,
                encoding="utf-8",
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(manifest_path.resolve()),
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

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin activation failed: ai.branespace.fixture.provider", stdout)
            self.assertIn("failure_code: activation_migration_phase_failed", stdout)
            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                self.assertEqual(sqlite_tables(connection), {PLUGIN_MIGRATION_TABLE})
                self.assertEqual(applied_plugin_migrations(connection), ())
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.failed",
                    "kernel.plugin.activation.failed",
                ),
            )

    def test_plugins_activate_is_idempotent_for_same_manifest_digest(self) -> None:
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
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(manifest_path.resolve()),
            )

            first_code, _, first_stderr = self.run_cli(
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

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn(
                "Plugin already activated: ai.branespace.fixture.provider",
                second_stdout,
            )
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.succeeded",))

    def test_plugins_activate_blocked_enabled_plugin_appends_failed_event(self) -> None:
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
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(manifest_path.resolve()),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.blocked",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin activation failed: ai.branespace.fixture.blocked", stdout)
            self.assertIn("failure_code: activation_manifest_invalid", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.failed",))


if __name__ == "__main__":
    unittest.main()
