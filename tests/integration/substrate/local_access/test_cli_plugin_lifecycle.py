from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.substrate.runtime.test_managed_storage_bootstrap import (
    PostgreSQLSelectedCliFixture,
)
from tests.support.substrate.cli import (
    LocalCliTestCase,
    append_malformed_activation_event,
    install_lifecycle_record,
    lifecycle_records_and_event_types,
    plugin_source_args,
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
        self.private_path = self.home / "data" / "plugins" / self.plugin_id / "plugin.sqlite3"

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
        with (
            select_core_storage(self.home) as selected,
            selected.plugin_configuration_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            return session.lifecycle.get(self.plugin_id), tuple(
                event
                for event in session.events.list_events()
                if event.payload.get("plugin_id") == self.plugin_id
            )

    def test_selected_cli_lifecycle_keeps_sql_artifacts_and_runtime_inert(self):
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
        self.assertFalse(self.private_path.exists())
        self.assertFalse(self.runtime_marker.exists())

    def faulted_install(self, *, unknown):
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

        with ExitStack() as storage:
            selected = storage.enter_context(select_core_storage(self.home))
            provider = selected.plugin_configuration_storage()
            # CLI dispatch closes the selection. Retain the same cleanup until it takes over.
            owner = SimpleNamespace(
                plugin_configuration_storage=FaultedProvider, close=storage.close
            )
            with patch("branespace.app.cli.main.select_core_storage", return_value=owner):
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
    SelectedPluginCliContract, PostgreSQLSelectedCliFixture, unittest.TestCase
):
    pass


class BranespaceCliTests(LocalCliTestCase):
    plugin_id = "ai.branespace.fixture.provider"

    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = root / ".branespace"
        self.sources = root / "plugin-sources"
        self.manifest = self.sources / "fixture.provider" / "plugin.json"

    def install_provider(self) -> str:
        return self.assert_cli_success(
            plugin_source_args("install", self.home, self.sources, self.plugin_id)
        )

    def _init_enabled_provider(self, *, resolve_paths: bool) -> None:
        write_manifest(
            self.manifest,
            plugin_id=self.plugin_id,
            name="Fixture Provider",
            entrypoints={"python": "fixture_runtime:Plugin"},
        )
        self.init_cli_home(self.home)
        install_lifecycle_record(
            self.home,
            plugin_id=self.plugin_id,
            name="Fixture Provider",
            state=PluginLifecycleState.ENABLED,
            source_root=str(self.sources.resolve() if resolve_paths else self.sources),
            manifest_path=str(self.manifest.resolve() if resolve_paths else self.manifest),
        )

    def _change_state(self, action: str, *, initial: PluginLifecycleState) -> str:
        self.init_cli_home(self.home)
        install_lifecycle_record(self.home, plugin_id=self.plugin_id, state=initial)
        return self.assert_cli_success(
            ["plugins", action, self.plugin_id, "--home", str(self.home)]
        )

    def _assert_lifecycle(self, state: PluginLifecycleState, events: tuple[str, ...]) -> None:
        records, event_types = lifecycle_records_and_event_types(self.home)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].state, state)
        self.assertEqual(event_types, events)

    def test_plugins_list_reports_malformed_activation_events_as_unavailable(
        self,
    ) -> None:
        self._init_enabled_provider(resolve_paths=False)
        append_malformed_activation_event(self.home, plugin_id=self.plugin_id)

        stdout = self.assert_cli_success(plugin_source_args("list", self.home, self.sources))

        self.assertIn("Activation registry: unavailable", stdout)
        self.assertIn("registry invalid:", stdout)
        self.assertIn(self.plugin_id, stdout)
        self.assertIn("  activated: no", stdout)
        self.assertIn("  runtime_loaded: no", stdout)

    def test_plugins_disable_installed_plugin_is_idempotent_without_event(self) -> None:
        stdout = self._change_state("disable", initial=PluginLifecycleState.INSTALLED)

        self.assertIn("Plugin already disabled: ai.branespace.fixture.provider", stdout)
        self._assert_lifecycle(PluginLifecycleState.INSTALLED, ())

    def test_plugins_enable_missing_plugin_fails_without_event(self) -> None:
        self.init_cli_home(self.home)

        code, stdout, stderr = self.run_cli(
            ["plugins", "enable", "ai.branespace.fixture.missing", "--home", str(self.home)]
        )

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("plugin is not installed: ai.branespace.fixture.missing", stderr)
        records, event_types = lifecycle_records_and_event_types(self.home)
        self.assertEqual(records, ())
        self.assertEqual(event_types, ())


if __name__ == "__main__":
    unittest.main()
