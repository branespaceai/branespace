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
from typing import Any
from unittest.mock import ANY, Mock, patch

from branespace.app.cli.commands.common import administration
from branespace.app.cli.main import main, plugin_commands
from branespace.app.runtime.storage.selection import SelectedCoreStorage, select_core_storage
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandError,
    PluginSettingsQueryError,
    get_plugin_settings,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.substrate.runtime.test_managed_storage_bootstrap import PostgreSQLTLSFixture
from tests.support.memory.providers.plugin import write_memory_settings_fixture

PLUGIN_ID = "ai.branespace.fixture.memory_settings"
PLUGIN_VERSION = "0.1.0"
MANIFEST_DIGEST = "sha256:" + ("1" * 64)
FIRST_REVISION = "revision-1"
SECOND_REVISION = "revision-2"
CREATED_AT = "2026-07-18T08:00:00.000Z"
UPDATED_AT = "2026-07-18T08:01:00.000Z"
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
    SelectedPluginSettingsCliContract, PostgreSQLTLSFixture, unittest.TestCase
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
            patch.dict(
                os.environ,
                {
                    "BRANESPACE_BOOT_RUNTIME": self.env["BRANESPACE_BOOT_RUNTIME"],
                },
            )
        )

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

    def test_help_exposes_only_bounded_plugin_settings_inputs(self) -> None:
        code, stdout, stderr = self.run_cli(["plugin-settings", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("list", stdout)
        self.assertIn("read", stdout)
        self.assertIn("replace", stdout)

        code, stdout, stderr = self.run_cli(["plugin-settings", "replace", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("--settings-json-stdin", stdout)
        self.assertIn("--expected-revision", stdout)
        self.assertIn("--expect-absent", stdout)
        self.assertIn("--plugin-source-root", stdout)
        self.assertIn("--actor-id", stdout)
        self.assertNotIn("--command-origin", stdout)
        self.assertNotIn("--provider-id", stdout)
        self.assertNotIn("--idempotency", stdout)

        for command in ("list", "read"):
            argv = ["plugin-settings", command]
            if command == "read":
                argv.append(PLUGIN_ID)
            argv.append("--help")
            with self.subTest(command=command):
                code, stdout, stderr = self.run_cli(argv)
                self.assertEqual(code, 0)
                self.assertEqual(stderr, "")
                self.assertNotIn("--plugin-source-root", stdout)
                self.assertNotIn("--actor-id", stdout)

    def test_absent_snapshot_is_a_sanitized_nonzero_query_result(self) -> None:
        app_home = self.root / "home"
        with configured_settings_command(
            "read",
            side_effect=PluginSettingsQueryError("plugin settings snapshot not found."),
        ) as get_settings:
            code, stdout, stderr = self.run_cli(
                [
                    "plugin-settings",
                    "read",
                    PLUGIN_ID,
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "plugin settings snapshot not found.\n")
        get_settings.assert_called_once_with(
            home=app_home, plugin_id=PLUGIN_ID, storage_provider=ANY
        )

    def test_first_replace_reads_complete_settings_from_stdin_and_expects_absence(
        self,
    ) -> None:
        app_home = self.root / "home"
        source_root = self.root / "plugins"
        result = snapshot(revision=FIRST_REVISION, event_type="kernel.plugin_settings.replaced")

        with configured_settings_command(
            "replace",
            return_value=result,
        ) as replace:
            code, stdout, stderr = self.run_cli(
                [
                    "plugin-settings",
                    "replace",
                    PLUGIN_ID,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(source_root),
                    "--settings-json-stdin",
                    "--expect-absent",
                    "--actor-id",
                    "local-user",
                ],
                stdin=json.dumps(SETTINGS),
            )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertEqual(json.loads(stdout), snapshot_json(result))
        self.assertNotIn("event_type", json.loads(stdout))
        replace.assert_called_once_with(
            storage_provider=ANY,
            home=app_home,
            plugin_source_roots=(source_root,),
            plugin_id=PLUGIN_ID,
            settings=SETTINGS,
            expected_revision=None,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="local-user",
        )

    def test_current_replace_requires_and_forwards_the_opaque_revision(self) -> None:
        result = snapshot(revision=SECOND_REVISION, updated_at=UPDATED_AT)

        with configured_settings_command(
            "replace",
            return_value=result,
        ) as replace:
            code, stdout, stderr = self.run_cli(
                [
                    "plugin-settings",
                    "replace",
                    PLUGIN_ID,
                    "--settings-json-stdin",
                    "--expected-revision",
                    FIRST_REVISION,
                ],
                stdin=json.dumps(SETTINGS),
            )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertEqual(
            stdout,
            json.dumps(snapshot_json(result), sort_keys=True, separators=(",", ":")) + "\n",
        )
        replace.assert_called_once_with(
            storage_provider=ANY,
            home=None,
            plugin_source_roots=(),
            plugin_id=PLUGIN_ID,
            settings=SETTINGS,
            expected_revision=FIRST_REVISION,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=None,
        )

    def test_stale_revision_failure_does_not_echo_settings(self) -> None:
        private_value = "PRIVATE_SETTING_VALUE_MUST_NOT_APPEAR"
        settings = {"ordinary_label": private_value}
        with configured_settings_command(
            "replace",
            side_effect=PluginSettingsCommandError("plugin settings revision conflict."),
        ):
            code, stdout, stderr = self.run_cli(
                [
                    "plugin-settings",
                    "replace",
                    PLUGIN_ID,
                    "--settings-json-stdin",
                    "--expected-revision",
                    "stale-revision",
                ],
                stdin=json.dumps(settings),
            )

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "plugin settings revision conflict.\n")
        self.assertNotIn(private_value, stderr)

    def test_settings_are_stdin_only_and_parse_errors_do_not_echo_values(self) -> None:
        private_value = "PRIVATE_SETTING_VALUE_MUST_NOT_APPEAR"
        cases = (
            [
                "plugin-settings",
                "replace",
                PLUGIN_ID,
                "--settings-json",
                private_value,
                "--expect-absent",
            ],
            [
                "plugin-settings",
                "replace",
                PLUGIN_ID,
                f"--settings-json-stdin={private_value}",
                "--expect-absent",
            ],
            [
                "plugin-settings",
                "replace",
                PLUGIN_ID,
                "--settings-json-stdin",
                "--expect-absent",
                "--private-extra",
                private_value,
            ],
        )

        for argv in cases:
            with self.subTest(argv=argv):
                code, stdout, stderr = self.run_cli(argv)
                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertEqual(
                    stderr,
                    "branespace: error: unrecognized arguments for sensitive command.\n",
                )
                self.assertNotIn(private_value, stderr)

        code, stdout, stderr = self.run_cli(
            [
                "plugin-settings",
                "replace",
                PLUGIN_ID,
                "--settings-json-stdin",
                "--expect-absent",
            ],
            stdin=private_value,
        )
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "settings-json-stdin must be a JSON object.\n")
        self.assertNotIn(private_value, stderr)

    def test_revision_preconditions_are_required_and_mutually_exclusive(self) -> None:
        base = [
            "plugin-settings",
            "replace",
            PLUGIN_ID,
            "--settings-json-stdin",
        ]
        cases = (
            base,
            [
                *base,
                "--expect-absent",
                "--expected-revision",
                FIRST_REVISION,
            ],
        )
        for argv in cases:
            with self.subTest(argv=argv):
                code, stdout, stderr = self.run_cli(argv, stdin="{}")
                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("branespace", stderr)
                self.assertNotIn(json.dumps(SETTINGS), stderr)

    def test_list_emits_ordered_canonical_json_without_local_paths(self) -> None:
        first = snapshot(plugin_id="ai.branespace.fixture.alpha", revision="revision-a")
        second = snapshot(plugin_id="ai.branespace.fixture.zeta", revision="revision-z")
        result = SimpleNamespace(
            app_home=Path("/tmp/private-local-home"),
            limit=50,
            returned_count=2,
            snapshots=(first, second),
        )
        with configured_settings_command(
            "list",
            return_value=result,
        ) as list_settings:
            code, stdout, stderr = self.run_cli(["plugin-settings", "list"])

        expected = {
            "limit": 50,
            "returned_count": 2,
            "snapshots": [snapshot_json(first), snapshot_json(second)],
        }
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertEqual(
            stdout,
            json.dumps(expected, sort_keys=True, separators=(",", ":")) + "\n",
        )
        self.assertNotIn("private-local-home", stdout)
        list_settings.assert_called_once_with(home=None, storage_provider=ANY)

    def test_replace_and_read_emit_the_same_snapshot_shape(self) -> None:
        result = snapshot(revision=FIRST_REVISION)
        inspect_result = SimpleNamespace(
            app_home=Path("/tmp/plugin-settings-cli-home"),
            snapshot=result,
        )
        with (
            configured_settings_command(
                "replace",
                return_value=result,
            ),
            configured_settings_command(
                "read",
                return_value=inspect_result,
            ),
        ):
            replace_code, replace_stdout, replace_stderr = self.run_cli(
                [
                    "plugin-settings",
                    "replace",
                    PLUGIN_ID,
                    "--settings-json-stdin",
                    "--expect-absent",
                ],
                stdin=json.dumps(SETTINGS),
            )
            read_code, read_stdout, read_stderr = self.run_cli(
                ["plugin-settings", "read", PLUGIN_ID]
            )

        self.assertEqual(replace_code, 0)
        self.assertEqual(read_code, 0)
        self.assertEqual(replace_stderr, "")
        self.assertEqual(read_stderr, "")
        self.assertEqual(json.loads(replace_stdout), json.loads(read_stdout))

    def test_real_cli_replacement_is_immediately_visible_to_shared_queries(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            source_root = root / "plugins"
            write_settings_fixture(source_root)
            self.assert_cli_succeeds(["init", "--home", str(app_home)])
            for command in ("install", "enable", "activate"):
                argv = ["plugins", command, PLUGIN_ID, "--home", str(app_home)]
                if command in {"install", "activate"}:
                    argv.extend(("--plugin-source-root", str(source_root)))
                self.assert_cli_succeeds(argv)

            first_code, first_stdout, first_stderr = self.run_cli(
                [
                    "plugin-settings",
                    "replace",
                    PLUGIN_ID,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(source_root),
                    "--settings-json-stdin",
                    "--expect-absent",
                ],
                stdin='{"mode":"local"}',
            )

            self.assertEqual(first_code, 0, first_stdout + first_stderr)
            self.assertEqual(first_stderr, "")
            first = json.loads(first_stdout)
            with select_core_storage(app_home) as selected:
                shared_first = get_plugin_settings(
                    home=app_home,
                    plugin_id=PLUGIN_ID,
                    storage_provider=selected.plugin_configuration_storage(),
                )
            self.assertEqual(first, snapshot_json(shared_first.snapshot))

            second_code, second_stdout, second_stderr = self.run_cli(
                [
                    "plugin-settings",
                    "replace",
                    PLUGIN_ID,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(source_root),
                    "--settings-json-stdin",
                    "--expected-revision",
                    first["revision"],
                ],
                stdin='{"mode":"cloud"}',
            )

            self.assertEqual(second_code, 0, second_stdout + second_stderr)
            self.assertEqual(second_stderr, "")
            second = json.loads(second_stdout)
            self.assertEqual(second["settings"], {"mode": "cloud"})
            self.assertNotEqual(second["revision"], first["revision"])

            stale_code, stale_stdout, stale_stderr = self.run_cli(
                [
                    "plugin-settings",
                    "replace",
                    PLUGIN_ID,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(source_root),
                    "--settings-json-stdin",
                    "--expected-revision",
                    first["revision"],
                ],
                stdin='{"mode":"local"}',
            )
            self.assertEqual(stale_code, 1)
            self.assertEqual(stale_stdout, "")
            self.assertEqual(stale_stderr, "plugin settings revision conflict.\n")

            list_code, list_stdout, list_stderr = self.run_cli(
                ["plugin-settings", "list", "--home", str(app_home)]
            )
            self.assertEqual(list_code, 0, list_stdout + list_stderr)
            self.assertEqual(list_stderr, "")
            listed = json.loads(list_stdout)
            self.assertEqual(listed["returned_count"], 1)
            self.assertEqual(listed["snapshots"], [second])

    def assert_cli_succeeds(self, args: list[str]) -> None:
        code, stdout, stderr = self.run_cli(args)
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")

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


def snapshot_json(value: Any) -> dict[str, object]:
    return {
        "plugin_id": value.plugin_id,
        "plugin_version": value.plugin_version,
        "manifest_digest": value.manifest_digest,
        "revision": value.revision,
        "settings": to_json_compatible(value.settings),
        "created_at": value.created_at,
        "updated_at": value.updated_at,
    }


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
