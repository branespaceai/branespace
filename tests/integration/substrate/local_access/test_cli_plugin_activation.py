from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PLUGIN_MIGRATION_TABLE,
    PluginMigration,
    applied_plugin_migrations,
    connect_plugin_database,
    plugin_database_path,
    run_plugin_migrations,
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
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(enabled_manifest.resolve()),
            )
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.installed",
                name="Installed Plugin",
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(installed_manifest.resolve()),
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
            self.assertIn(f"  manifest: {enabled_manifest.resolve()}", stdout)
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
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(manifest_path.resolve()),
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
            self.assertIn(f"  manifest: {manifest_path.resolve()}", stdout)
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
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(first_manifest.resolve()),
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
            self.assertIn(f"    - {first_manifest.resolve()}", stdout)
            self.assertIn(f"    - {second_manifest.resolve()}", stdout)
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
            self.assertIn(
                "Lifecycle registry: unavailable (plugin configuration storage unavailable)", stdout
            )
            self.assertIn(
                "Activation preflight: unavailable (plugin configuration storage unavailable)",
                stdout,
            )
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

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activated plugin: ai.branespace.fixture.provider", stdout)
            self.assertIn("runtime_loaded: no", stdout)
            self.assertFalse((app_home / "data" / "plugins").exists())
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.succeeded",))

    def test_equivalent_source_root_spellings_keep_release_current_through_restart_loading(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            plugin_dir = plugin_source_root / "fixture.provider"
            manifest_path = plugin_dir / "plugin.json"
            plugin_id = "ai.branespace.fixture.canonical_source"
            capability_name = "fixture.canonical_source.observe"
            provider_id = "ai.branespace.fixture.canonical_source.default"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                name="Canonical Source Fixture",
                provides=(capability_name,),
                entrypoints={"python": "canonical_source_runtime:register"},
            )
            (plugin_dir / "canonical_source_runtime.py").write_text(
                "\n".join(
                    (
                        "def register(context):",
                        "    context.provide_capability(",
                        f"        provider_id={provider_id!r},",
                        f"        capability_name={capability_name!r},",
                        "        risk_class='low',",
                        "    )",
                        "",
                    )
                ),
                encoding="utf-8",
            )
            relative_source_root = Path(os.path.relpath(plugin_source_root, Path.cwd()))
            self.run_cli(["init", "--home", str(app_home)])

            install_code, install_stdout, install_stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    plugin_id,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            reinstall_code, reinstall_stdout, reinstall_stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    plugin_id,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(relative_source_root),
                ]
            )
            enable_code, enable_stdout, enable_stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    plugin_id,
                    "--home",
                    str(app_home),
                ]
            )
            activate_code, activate_stdout, activate_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    plugin_id,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(relative_source_root),
                ]
            )

            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(relative_source_root,),
            )
            records, event_types = lifecycle_records_and_event_types(app_home)

        self.assertEqual(install_code, 0, install_stdout + install_stderr)
        self.assertEqual(install_stderr, "")
        self.assertEqual(reinstall_code, 0, reinstall_stdout + reinstall_stderr)
        self.assertEqual(reinstall_stderr, "")
        self.assertIn(f"Plugin already installed: {plugin_id}", reinstall_stdout)
        self.assertEqual(enable_code, 0, enable_stdout + enable_stderr)
        self.assertEqual(enable_stderr, "")
        self.assertEqual(activate_code, 0, activate_stdout + activate_stderr)
        self.assertEqual(activate_stderr, "")
        self.assertIn(f"Activated plugin: {plugin_id}", activate_stdout)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].source_root, str(plugin_source_root.resolve()))
        self.assertEqual(records[0].manifest_path, str(manifest_path.resolve()))
        self.assertEqual(
            event_types,
            (
                "kernel.plugin.installed",
                "kernel.plugin.enabled",
                "kernel.plugin.activation.succeeded",
            ),
        )
        self.assertEqual(
            [(item.plugin_id, item.state) for item in runtime.plugin_results],
            [(plugin_id, PluginRuntimeLoadState.LOADED)],
        )
        self.assertEqual(
            runtime.active_capabilities.providers_for(capability_name),
            (provider_id,),
        )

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
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(manifest_path.resolve()),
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
