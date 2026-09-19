from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from tests.support.substrate.cli import (
    LocalCliTestCase,
    append_malformed_activation_event,
    install_lifecycle_record,
    lifecycle_records_and_event_types,
    write_manifest,
)


class BranespaceCliTests(LocalCliTestCase):
    def test_plugins_list_reports_source_and_durable_lifecycle_states(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            enabled_manifest = plugin_source_root / "fixture.provider" / "plugin.json"
            source_only_manifest = plugin_source_root / "fixture.source_only" / "plugin.json"
            write_manifest(
                enabled_manifest,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
            )
            write_manifest(
                source_only_manifest,
                plugin_id="ai.branespace.fixture.source_only",
                name="Source Only",
            )
            self.run_cli(["init", "--home", str(app_home)])
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                store.install(
                    plugin_id="ai.branespace.fixture.provider",
                    name="Fixture Provider",
                    version="0.1.0",
                    source_root=str(plugin_source_root),
                    manifest_path=str(enabled_manifest),
                )
                store.update_state(
                    plugin_id="ai.branespace.fixture.provider",
                    state=PluginLifecycleState.ENABLED,
                )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "list",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Source manifests: 2 discovered, 0 invalid, 0 conflicts", stdout)
            self.assertIn("Lifecycle registry: 1 durable record", stdout)
            self.assertIn("Activation registry: available", stdout)
            self.assertIn("ai.branespace.fixture.provider", stdout)
            self.assertIn("  source: discovered", stdout)
            self.assertIn("  installed: yes", stdout)
            self.assertIn("  enabled: yes", stdout)
            self.assertIn("  activated: no", stdout)
            self.assertIn("  runtime_loaded: no", stdout)
            self.assertIn("ai.branespace.fixture.source_only", stdout)
            self.assertIn("  name: Source Only", stdout)
            self.assertIn("  installed: no", stdout)
            self.assertIn("  enabled: no", stdout)

    def test_plugins_list_reports_current_activation_from_events_and_source_digest(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            plugin_id = "ai.branespace.fixture.provider"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(manifest_path.resolve()),
            )
            self.run_cli(
                [
                    "plugins",
                    "activate",
                    plugin_id,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "list",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn(plugin_id, stdout)
            self.assertIn("  activated: yes", stdout)
            self.assertIn("  runtime_loaded: no", stdout)

    def test_plugins_list_reports_malformed_activation_events_as_unavailable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            plugin_id = "ai.branespace.fixture.provider"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            append_malformed_activation_event(app_home, plugin_id=plugin_id)

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "list",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activation registry: unavailable", stdout)
            self.assertIn("registry invalid:", stdout)
            self.assertIn(plugin_id, stdout)
            self.assertIn("  activated: no", stdout)
            self.assertIn("  runtime_loaded: no", stdout)

    def test_plugins_list_does_not_initialize_missing_home(self) -> None:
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
                    "list",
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
            self.assertIn("Activation registry: unavailable (database missing)", stdout)
            self.assertIn("ai.branespace.fixture.provider", stdout)
            self.assertIn("  source: discovered", stdout)
            self.assertIn("  installed: unavailable", stdout)
            self.assertIn("  enabled: unavailable", stdout)
            self.assertFalse(app_home.exists())

    def test_plugins_install_persists_lifecycle_record_and_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
            )
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Installed plugin: ai.branespace.fixture.provider", stdout)
            self.assertIn("state: installed", stdout)
            self.assertIn("enabled: no", stdout)
            self.assertIn("activated: no", stdout)
            self.assertIn("runtime_loaded: no", stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].plugin_id, "ai.branespace.fixture.provider")
            self.assertEqual(records[0].name, "Fixture Provider")
            self.assertEqual(records[0].state, PluginLifecycleState.INSTALLED)
            self.assertEqual(records[0].source_root, str(plugin_source_root.resolve()))
            self.assertEqual(records[0].manifest_path, str(manifest_path.resolve()))
            self.assertEqual(event_types, ("kernel.plugin.installed",))

    def test_plugins_install_is_idempotent_without_duplicate_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
            )
            self.run_cli(["init", "--home", str(app_home)])

            first_code, _, first_stderr = self.run_cli(
                [
                    "plugins",
                    "install",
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
                    "install",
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
                "Plugin already installed: ai.branespace.fixture.provider",
                second_stdout,
            )
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(event_types, ("kernel.plugin.installed",))

    def test_plugins_install_replaces_changed_release_and_reports_new_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                version="0.1.0",
            )
            self.run_cli(["init", "--home", str(app_home)])
            first_code, _, first_stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            enable_code, _, enable_stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                version="0.1.1",
            )

            replace_code, replace_stdout, replace_stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertEqual(enable_code, 0)
            self.assertEqual(enable_stderr, "")
            self.assertEqual(replace_code, 0)
            self.assertEqual(replace_stderr, "")
            self.assertIn(
                "Replaced plugin release: ai.branespace.fixture.provider",
                replace_stdout,
            )
            self.assertIn("version: 0.1.1", replace_stdout)
            self.assertIn("state: installed", replace_stdout)
            self.assertIn("enabled: no", replace_stdout)
            self.assertIn("activated: no", replace_stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].version, "0.1.1")
            self.assertEqual(records[0].state, PluginLifecycleState.INSTALLED)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.installed",
                    "kernel.plugin.enabled",
                    "kernel.plugin.release.replaced",
                ),
            )

    def test_plugins_install_requires_initialized_database_without_creating_home(self) -> None:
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
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("Branespace home is not initialized", stderr)
            self.assertFalse(app_home.exists())

    def test_plugins_install_rejects_unclean_source_catalog_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            invalid_manifest_path = plugin_source_root / "broken" / "plugin.json"
            invalid_manifest_path.parent.mkdir(parents=True)
            invalid_manifest_path.write_text("[]", encoding="utf-8")
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("source catalog has errors", stderr)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(records, ())
            self.assertEqual(event_types, ())

    def test_plugins_install_rejects_missing_source_plugin_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.available" / "plugin.json",
                plugin_id="ai.branespace.fixture.available",
            )
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.missing",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("source plugin not found: ai.branespace.fixture.missing", stderr)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(records, ())
            self.assertEqual(event_types, ())

    def test_plugins_enable_persists_enabled_state_and_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(app_home, plugin_id="ai.branespace.fixture.provider")

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Enabled plugin: ai.branespace.fixture.provider", stdout)
            self.assertIn("state: enabled", stdout)
            self.assertIn("enabled: yes", stdout)
            self.assertIn("activated: no", stdout)
            self.assertIn("runtime_loaded: no", stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, PluginLifecycleState.ENABLED)
            self.assertEqual(event_types, ("kernel.plugin.enabled",))

    def test_plugins_enable_is_idempotent_without_duplicate_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                state=PluginLifecycleState.ENABLED,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin already enabled: ai.branespace.fixture.provider", stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, PluginLifecycleState.ENABLED)
            self.assertEqual(event_types, ())

    def test_plugins_disable_persists_disabled_state_and_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                state=PluginLifecycleState.ENABLED,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "disable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Disabled plugin: ai.branespace.fixture.provider", stdout)
            self.assertIn("state: disabled", stdout)
            self.assertIn("enabled: no", stdout)
            self.assertIn("activated: no", stdout)
            self.assertIn("runtime_loaded: no", stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, PluginLifecycleState.DISABLED)
            self.assertEqual(event_types, ("kernel.plugin.disabled",))

    def test_plugins_disable_installed_plugin_is_idempotent_without_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(app_home, plugin_id="ai.branespace.fixture.provider")

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "disable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin already disabled: ai.branespace.fixture.provider", stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, PluginLifecycleState.INSTALLED)
            self.assertEqual(event_types, ())

    def test_plugins_enable_missing_plugin_fails_without_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    "ai.branespace.fixture.missing",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("plugin is not installed: ai.branespace.fixture.missing", stderr)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(records, ())
            self.assertEqual(event_types, ())

    def test_plugins_enable_requires_initialized_database_without_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("Branespace home is not initialized", stderr)
            self.assertFalse(app_home.exists())


if __name__ == "__main__":
    unittest.main()
