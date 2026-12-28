from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.cli.commands.common import administration
from branespace.app.cli.main import main, plugin_commands
from branespace.app.runtime.storage.selection import SelectedCoreStorage, select_core_storage
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandError,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.substrate.runtime.test_managed_storage_bootstrap import (
    PostgreSQLSelectedCliFixture,
)
from tests.support.memory.providers.plugin import write_memory_settings_fixture

PLUGIN_ID = "ai.branespace.fixture.memory_settings"
REPLACE = ("plugin-settings", "replace", PLUGIN_ID)
REPLACE_STDIN = (*REPLACE, "--settings-json-stdin")
PLUGIN_VERSION = "0.1.0"
MANIFEST_DIGEST = "sha256:" + ("1" * 64)
CREATED_AT = "2026-07-18T08:00:00.000Z"
SETTINGS = {
    "embedding_target": {
        "model_id": "text-embedding-3-small",
        "provider_id": "ai.branespace.provider.openai.embedding",
    },
    "retention_target": {
        "model_id": "gpt-5.5",
        "provider_id": "ai.branespace.provider.openai.default",
    },
}


class SelectedPluginSettingsCliContract:
    def activate_fixture(self, *, model_selectors=False):
        self.sources = self.root / "plugins"
        if model_selectors:
            write_memory_settings_fixture(self.sources)
        else:
            write_settings_fixture(self.sources)
        for action in ("install", "enable", "activate"):
            arguments = ["plugins", action, PLUGIN_ID, "--home", str(self.home)]
            if action in {"install", "activate"}:
                arguments.extend(("--plugin-source-root", str(self.sources)))
            code, output, error = self.run_cli(arguments)
            self.assertEqual(code, 0, output + error)

    def settings_arguments(self, action, *, revision=None):
        arguments = ["plugin-settings", action]
        if action != "list":
            arguments.append(PLUGIN_ID)
        arguments.extend(("--home", str(self.home)))
        if action == "replace":
            arguments.extend(("--plugin-source-root", str(self.sources), "--settings-json-stdin"))
            arguments.extend(
                ("--expect-absent",) if revision is None else ("--expected-revision", revision)
            )
        return arguments

    def settings_command(self, action, *, values=None, revision=None, expected=0):
        code, output, error = self.run_cli(
            self.settings_arguments(action, revision=revision),
            stdin="" if values is None else json.dumps(values),
        )
        self.assertEqual(code, expected, output + error)
        self.assertNotIn("Traceback", error)
        if expected == 0:
            self.assertEqual(error, "")
            return json.loads(output)
        self.assertEqual(output, "")
        return error

    def settings_facts(self):
        with (
            select_core_storage(self.home) as selected,
            selected.plugin_configuration_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            return session.settings.get(plugin_id=PLUGIN_ID), session.events.list_events_by_type(
                event_types=("kernel.plugin_settings.replaced",)
            )

    def test_selected_cli_revision_replacement_and_inspection_share_durable_state(self):
        self.activate_fixture()
        self.assertEqual(self.settings_command("list")["snapshots"], [])
        self.assertIn("not found", self.settings_command("read", expected=1))
        first = self.settings_command("replace", values={"mode": "local"})
        second = self.settings_command(
            "replace", values={"mode": "cloud"}, revision=first["revision"]
        )
        self.assertNotEqual(second["revision"], first["revision"])
        before = self.settings_facts()
        self.assertIn(
            "revision conflict",
            self.settings_command(
                "replace", values={"mode": "local"}, revision=first["revision"], expected=1
            ),
        )
        self.assertEqual(self.settings_facts(), before)
        self.assertEqual(self.settings_command("read"), second)
        self.assertEqual(self.settings_command("list")["snapshots"], [second])
        self.assertEqual(before[0].settings, {"mode": "cloud"})
        self.assertEqual(len(before[1]), 2)
        self.assertEqual(
            [dict(event.payload["settings"]) for event in before[1]],
            [{"mode": "local"}, {"mode": "cloud"}],
        )

    def test_selected_cli_model_selectors_and_secret_rejection_use_runtime_authority(self):
        self.activate_fixture(model_selectors=True)
        saved = self.settings_command("replace", values=SETTINGS)
        self.assertEqual(saved["settings"], SETTINGS)
        before = self.settings_facts()
        error = self.settings_command(
            "replace",
            values={**SETTINGS, "api_key": "PRIVATE_SYNTHETIC_VALUE"},
            revision=saved["revision"],
            expected=1,
        )
        self.assertNotIn("PRIVATE_SYNTHETIC_VALUE", error)
        self.assertEqual(self.settings_facts(), before)

    def interrupted_replacement(self, *, unknown):
        self.activate_fixture()
        original = SelectedCoreStorage.conversation_storage
        attempts = []

        def interrupted(owner):
            provider = original(owner)

            @contextmanager
            def session(**options):
                with provider.session(**options) as session:
                    if not options.get("readonly", False):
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

            return SimpleNamespace(session=session)

        with patch.object(SelectedCoreStorage, "conversation_storage", interrupted):
            code, output, error = PluginSettingsCliTests.run_cli(
                self, self.settings_arguments("replace"), stdin='{"mode":"local"}'
            )
        self.assertEqual(attempts, [True])
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertNotIn("Selected storage cleanup", error)
        self.assertNotIn("private diagnostic", error)
        self.assertNotIn("Traceback", error)
        return error

    def test_selected_cli_confirmed_abort_preserves_settings_and_event_atomicity(self):
        self.interrupted_replacement(unknown=False)
        self.assertEqual(self.settings_facts(), (None, ()))
        self.settings_command("replace", values={"mode": "cloud"})
        self.assertEqual(len(self.settings_facts()[1]), 1)

    def test_selected_cli_uncertain_commit_keeps_one_write_without_retry(self):
        error = self.interrupted_replacement(unknown=True)
        self.assertIn("unconfirmed", error)
        snapshot, events = self.settings_facts()
        self.assertEqual(snapshot.settings, {"mode": "local"})
        self.assertEqual(len(events), 1)


class SQLiteSelectedPluginSettingsCliTests(SelectedPluginSettingsCliContract, unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / "home"
        self.assertEqual(self.run_cli(["init", "--home", str(self.home)])[0], 0)

    def run_cli(self, arguments, *, stdin=""):
        return PluginSettingsCliTests.run_cli(self, arguments, stdin=stdin)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "requires disposable TLS PostgreSQL"
)
class PostgreSQLSelectedPluginSettingsCliTests(
    SelectedPluginSettingsCliContract, PostgreSQLSelectedCliFixture, unittest.TestCase
):
    def run_cli(self, arguments, *, stdin=""):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "branespace", *arguments],
            cwd=self.source,
            env=self.env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=30,
        )
        for name in ("BRANESPACE_BOOT_OPERATOR", "BRANESPACE_BOOT_RUNTIME"):
            if secret := self.env.get(name):
                self.assertNotIn(secret, result.stdout + result.stderr)
        return result.returncode, result.stdout, result.stderr


class PluginSettingsCliTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_settings_commands_leave_an_uninitialized_home_untouched(self):
        home = self.root / "missing"
        for action in ("list", "read", "replace"):
            arguments = ["plugin-settings", action]
            if action != "list":
                arguments.append(PLUGIN_ID)
            arguments.extend(("--home", str(home)))
            if action == "replace":
                arguments.extend(("--settings-json-stdin", "--expect-absent"))
            with self.subTest(action=action):
                code, output, error = self.run_cli(arguments, stdin='{"mode":"local"}')
                self.assertEqual(code, 1)
                self.assertEqual(output, "")
                self.assertNotIn("Traceback", error)
                self.assertFalse(home.exists())

    def test_stale_revision_failure_does_not_echo_settings(self) -> None:
        private_value = "PRIVATE_SETTING_VALUE_MUST_NOT_APPEAR"
        settings = {"ordinary_label": private_value}
        with configured_settings_command(
            "replace",
            side_effect=PluginSettingsCommandError("plugin settings revision conflict."),
        ):
            code, stdout, stderr = self.run_cli(
                [*REPLACE_STDIN, "--expected-revision", "stale-revision"],
                stdin=json.dumps(settings),
            )

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "plugin settings revision conflict.\n")
        self.assertNotIn(private_value, stderr)

    def run_cli(
        self,
        args: list[str],
        *,
        stdin: str = "",
    ) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()

        with (
            patch(
                "branespace.bootstrap.home.paths.default_home",
                return_value=self.root / "default-home",
            ),
            patch("sys.stdin", io.StringIO(stdin)),
            patch("sys.stdout", stdout),
            patch("sys.stderr", stderr),
        ):
            try:
                code = main(args)
            except SystemExit as exc:
                code = int(exc.code)

        return code, stdout.getvalue(), stderr.getvalue()


@contextmanager
def configured_settings_command(action, **options):
    command = Mock(**options)
    handler = getattr(administration, f"run_plugin_settings_{action}")
    with patch.dict(plugin_commands.COMMANDS, {handler: command}):
        yield command


def snapshot(
    *,
    plugin_id: str = PLUGIN_ID,
    revision: str,
    updated_at: str = CREATED_AT,
    event_type: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        plugin_id=plugin_id,
        plugin_version=PLUGIN_VERSION,
        manifest_digest=MANIFEST_DIGEST,
        revision=revision,
        settings=SETTINGS,
        created_at=CREATED_AT,
        updated_at=updated_at,
        event_type=event_type,
    )


def write_settings_fixture(source_root: Path) -> None:
    plugin_dir = source_root / "memory-settings"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "runtime.py").write_text(
        "def register(context):\n    return None\n",
        encoding="utf-8",
    )
    (plugin_dir / "plugin.json").write_text(
        json.dumps(
            {
                "id": PLUGIN_ID,
                "name": "Memory Settings CLI Fixture",
                "version": PLUGIN_VERSION,
                "type": "feature",
                "entrypoints": {"python": "runtime:register"},
                "capabilities": {"provides": [], "requires": []},
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {
                    "type": "object",
                    "properties": {
                        "mode": {
                            "type": "string",
                            "enum": ["local", "cloud"],
                        }
                    },
                    "required": ["mode"],
                    "additionalProperties": False,
                },
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
