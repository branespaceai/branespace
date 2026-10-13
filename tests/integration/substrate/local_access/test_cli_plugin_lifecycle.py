from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    connect_plugin_database,
    plugin_database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.substrate.runtime.test_managed_storage_bootstrap import PostgreSQLTLSFixture
from tests.support.substrate.cli import (
    LocalCliTestCase,
    append_malformed_activation_event,
    install_lifecycle_record,
    lifecycle_records_and_event_types,
    write_manifest,
)


class SelectedPluginCliContract:
    plugin_id = "ai.branespace.fixture.selected_cli"

    def prepare_plugin(self):
        self.sources = self.root / "plugin-sources"
        manifest = self.sources / "fixture" / "plugin.json"
        write_manifest(
            manifest,
            plugin_id=self.plugin_id,
            name="Selected CLI fixture",
            entrypoints={"python": "fixture_runtime:Plugin"},
            migrations=("migrations/0001_init.sql",),
        )
        document = json.loads(manifest.read_text())
        document["runtime_artifacts"] = ["fixture_runtime.py", "migrations/0001_init.sql"]
        manifest.write_text(json.dumps(document))
        self.runtime_marker = self.root / "runtime-executed"
        (manifest.parent / "fixture_runtime.py").write_text(
            f"from pathlib import Path\nPath({str(self.runtime_marker)!r}).write_text('executed')\n"
            "class Plugin: pass\n"
        )
        migration = manifest.parent / "migrations" / "0001_init.sql"
        migration.parent.mkdir()
        migration.write_text(
            "CREATE TABLE plugin_notes (body TEXT NOT NULL);\n"
            "INSERT INTO plugin_notes VALUES ('once');\n"
        )
        self.private_path = plugin_database_path(self.home, plugin_id=self.plugin_id)

    def arguments(self, action):
        arguments = ["plugins", action]
        if action not in {"list", "preflight"}:
            arguments.append(self.plugin_id)
        arguments.extend(("--home", str(self.home)))
        if action in {"list", "preflight", "install", "activate"}:
            arguments.extend(("--plugin-source-root", str(self.sources)))
        return arguments

    def command(self, action, *, expected=0):
        code, output, error = self.run_cli(self.arguments(action))
        self.assertEqual(code, expected, output + error)
        self.assertNotIn("Traceback", error)
        return output

    def facts(self):
        provider = select_core_storage(self.home).plugin_configuration_storage()
        with provider.session(readonly=True) as session, session.read_snapshot():
            return session.lifecycle.get(self.plugin_id), tuple(
                event
                for event in session.events.list_events()
                if event.payload.get("plugin_id") == self.plugin_id
            )

    def test_selected_cli_lifecycle_keeps_private_migrations_and_activation_inert(self):
        self.prepare_plugin()
        self.assertIn(self.plugin_id, self.command("list"))
        self.command("preflight")
        self.assertFalse(self.private_path.exists())
        self.command("install")
        installed = self.facts()
        self.command("install")
        self.assertEqual(self.facts(), installed)
        self.command("enable")
        self.command("preflight")
        self.assertFalse(self.private_path.exists())
        self.assertIn("Activated plugin:", self.command("activate"))
        self.assertFalse(self.runtime_marker.exists())
        active = self.facts()
        self.assertEqual(active[0].state, PluginLifecycleState.ENABLED)
        self.assertEqual(
            tuple(event.event_type for event in active[1]),
            (
                "kernel.plugin.installed",
                "kernel.plugin.enabled",
                "kernel.plugin.migration.succeeded",
                "kernel.plugin.activation.succeeded",
            ),
        )
        self.command("activate")
        self.assertEqual(self.facts(), active)
        listing = self.command("list")
        self.assertIn("  activated: yes", listing)
        self.assertIn("  runtime_loaded: no", listing)
        self.command("disable")
        self.assertEqual(self.facts()[0].state, PluginLifecycleState.DISABLED)
        self.command("activate", expected=1)
        self.command("enable")
        self.command("activate")
        with closing(connect_plugin_database(self.private_path)) as connection:
            self.assertEqual(
                connection.execute("SELECT count(*) FROM plugin_notes").fetchone()[0], 1
            )
        self.assertFalse(self.runtime_marker.exists())

    def faulted_install(self, *, unknown):
        selected = select_core_storage(self.home)
        provider = selected.plugin_configuration_storage()
        attempts = []

        class FaultedProvider:
            @contextmanager
            def session(self, **options):
                with provider.session(**options) as session:
                    transaction = session.transaction

                    @contextmanager
                    def interrupted_transaction():
                        attempts.append(True)
                        with transaction() as scope:
                            yield scope
                            if not unknown:
                                raise PluginConfigurationStorageError("private diagnostic")
                        raise TransactionCommitOutcomeUnknownError("private diagnostic")

                    session.transaction = interrupted_transaction
                    yield session

        selected = SimpleNamespace(plugin_configuration_storage=lambda: FaultedProvider())
        with patch("branespace.app.cli.main.select_core_storage", return_value=selected):
            result = LocalCliTestCase.run_cli(self, self.arguments("install"))
        self.assertEqual(attempts, [True])
        self.assertEqual(result[0], 1)
        self.assertEqual(result[1], "")
        self.assertNotIn("private diagnostic", result[2])
        self.assertNotIn("Traceback", result[2])
        return result[2]

    def test_selected_cli_reports_confirmed_abort_without_partial_installation(self):
        self.prepare_plugin()
        before = self.facts()
        self.faulted_install(unknown=False)
        self.assertEqual(self.facts(), before)
        self.command("install")
        self.assertEqual(self.facts()[0].state, PluginLifecycleState.INSTALLED)

    def test_selected_cli_keeps_uncertain_commit_and_does_not_retry_installation(self):
        self.prepare_plugin()
        self.assertIn("unconfirmed", self.faulted_install(unknown=True))
        record, events = self.facts()
        self.assertEqual(record.state, PluginLifecycleState.INSTALLED)
        self.assertEqual(tuple(event.event_type for event in events), ("kernel.plugin.installed",))


class SQLiteSelectedPluginCliTests(SelectedPluginCliContract, LocalCliTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / "home"
        self.assertEqual(self.run_cli(["init", "--home", str(self.home)])[0], 0)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "requires disposable TLS PostgreSQL"
)
class PostgreSQLSelectedPluginCliTests(
    SelectedPluginCliContract, PostgreSQLTLSFixture, unittest.TestCase
):
    def setUp(self):
        super().setUp()
        code, output, error = self.run_cli(
            [
                "init",
                "--home",
                str(self.home),
                "--storage-engine",
                "postgresql",
                "--destination",
                str(self.setup_file),
            ]
        )
        self.assertEqual(code, 0, output + error)
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.enterContext(
            patch.dict(os.environ, {"BRANESPACE_BOOT_RUNTIME": self.env["BRANESPACE_BOOT_RUNTIME"]})
        )

    def run_cli(self, arguments):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "branespace", *arguments],
            cwd=self.source,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        for name in ("BRANESPACE_BOOT_OPERATOR", "BRANESPACE_BOOT_RUNTIME"):
            if secret := self.env.get(name):
                self.assertNotIn(secret, result.stdout + result.stderr)
        return result.returncode, result.stdout, result.stderr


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
            self.assertIn(
                "Lifecycle registry: unavailable (plugin configuration storage unavailable)", stdout
            )
            self.assertIn(
                "Activation registry: unavailable (plugin configuration storage unavailable)",
                stdout,
            )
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
