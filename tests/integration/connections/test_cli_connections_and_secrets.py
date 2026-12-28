from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.presenters.rendering_values import print_json_map
from tests.support.connections.fixtures import OPENAI_CONNECTION_TYPE_ID, OPENAI_PLUGIN_ID
from tests.support.plugins.catalog import conformance_plugin_directory
from tests.support.substrate.cli import (
    LocalCliTestCase,
    RecordingSecretVault,
)


def _connection_id(stdout: str) -> str:
    line = next(line for line in stdout.splitlines() if line.startswith("connection_id: "))
    return line.removeprefix("connection_id: ")


def _onboard_args(home: Path, source: Path) -> list[str]:
    return [
        "connections",
        "onboard",
        "--home",
        str(home),
        "--plugin-source-root",
        str(source),
        "--connection-type-id",
        OPENAI_CONNECTION_TYPE_ID,
        "--display-name",
        "OpenAI personal",
        "--settings-json",
        "{}",
    ]


class BranespaceCliTests(LocalCliTestCase):
    def test_recovery_selection_releases_startup_custody_before_dispatch(self) -> None:
        from importlib import import_module

        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        cli = import_module("branespace.app.cli.main")
        with tempfile.TemporaryDirectory() as directory:
            home = (Path(directory) / "home").resolve()
            code, stdout, stderr = self.run_cli(["init", "--home", str(home)])
            self.assertEqual(code, 0, stdout + stderr)
            original_select = cli.select_core_storage
            observed = []

            def select(target):
                # Selection must not overlap maintenance of the same home.
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    personal_storage_maintenance(target, require_existing=True),
                ):
                    self.fail("storage selection lacked startup custody")
                observed.append("selected")
                return original_select(target)

            def dispatch(args, *, selected_storage):
                self.assertIsNotNone(selected_storage)
                # Recovery must be able to acquire exclusive custody later.
                with personal_storage_maintenance(home, require_existing=True) as custody:
                    custody.require(home)
                observed.append("dispatched")
                return 0

            with (
                patch.object(cli, "select_core_storage", side_effect=select),
                patch.object(cli, "_dispatch", side_effect=dispatch),
            ):
                code, stdout, stderr = self.run_cli(
                    [
                        "connections",
                        "oauth",
                        "recover-tool-use",
                        "00000000-0000-4000-8000-000000000001",
                        "--home",
                        str(home),
                        "--owner-pid",
                        "1",
                        "--stopped-node-maintenance",
                    ]
                )
            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(observed, ["selected", "dispatched"])

    def test_oauth_inspection_receives_startup_application_services(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / ".branespace"
            code, stdout, stderr = self.run_cli(["init", "--home", str(home)])
            self.assertEqual(code, 0, stdout + stderr)
            for group, expected in (
                ("oauth", "OAuth operation not found."),
                ("oauth-client-registrations", "Client registration not found."),
                ("oauth-client-selections", "Client selection not found."),
            ):
                with self.subTest(command=group):
                    code, stdout, stderr = self.run_cli(
                        [
                            "connections",
                            group,
                            "show",
                            "00000000-0000-4000-8000-000000000001",
                            "--home",
                            str(home),
                        ]
                    )
                    self.assertEqual(code, 1, stdout + stderr)
                    self.assertEqual(stderr.strip(), expected)

    def test_trace_inspection_receives_startup_application_reader(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / ".branespace"
            code, stdout, stderr = self.run_cli(["init", "--home", str(home)])
            self.assertEqual(code, 0, stdout + stderr)
            code, stdout, stderr = self.run_cli(
                ["capability-invocations", "traces", "--home", str(home)]
            )
            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("database_error: none", stdout)
            self.assertIn("returned_count: 0", stdout)

    def _init_openai(self, home: Path) -> Path:
        source = conformance_plugin_directory("provider.openai").parent
        self.init_cli_home(home)
        self.install_enable_activate(home, OPENAI_PLUGIN_ID, source)
        return source

    def _create_openai_connection(
        self, home: Path, source: Path, *, settings_json: str, actor_id: str | None = None
    ) -> str:
        actor = [] if actor_id is None else ["--actor-id", actor_id]
        stdout = self.assert_cli_success(
            [
                "connections",
                "create",
                "--home",
                str(home),
                "--plugin-source-root",
                str(source),
                "--connection-type-id",
                OPENAI_CONNECTION_TYPE_ID,
                "--display-name",
                "OpenAI personal",
                "--settings-json",
                settings_json,
                "--secret-refs-json",
                '{"api_key":"os:openai.personal"}',
                *actor,
            ]
        )
        self.assertIn("Created connection", stdout)
        return _connection_id(stdout)

    def test_connections_create_list_inspect_and_default_set(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = self._init_openai(app_home)
            connection_id = self._create_openai_connection(
                app_home,
                plugin_source_root,
                settings_json='{"organization_id":"org_123"}',
                actor_id="user",
            )
            self.assertTrue(connection_id.startswith("conn_"))

            list_stdout = self.assert_cli_success(["connections", "list", "--home", str(app_home)])
            inspect_stdout = self.assert_cli_success(
                ["connections", "inspect", connection_id, "--home", str(app_home)]
            )
            default_stdout = self.assert_cli_success(
                [
                    "connections",
                    "default-set",
                    "--home",
                    str(app_home),
                    "--connection-type-id",
                    OPENAI_CONNECTION_TYPE_ID,
                    "--connection-id",
                    connection_id,
                    "--actor-id",
                    "user",
                ]
            )

        self.assertIn(connection_id, list_stdout)
        self.assertIn(connection_id, inspect_stdout)
        self.assertIn("secret_refs:", inspect_stdout)
        self.assertIn('  "api_key": "os:openai.personal"', inspect_stdout)
        self.assertIn(connection_id, default_stdout)

    def test_connections_onboard_reads_secret_values_from_stdin_and_does_not_echo_them(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            vault = RecordingSecretVault()
            plugin_source_root = self._init_openai(app_home)

            with (
                patch(
                    "branespace.app.services.governance.secrets.composition.default_secret_vault_registry",
                    return_value=vault,
                ),
                patch("sys.stdin", io.StringIO('{"api_key":"sk-test"}')),
            ):
                stdout = self.assert_cli_success(
                    [*_onboard_args(app_home, plugin_source_root), "--secret-values-json-stdin"]
                )

        self.assertIn("Created connection", stdout)
        self.assertIn("os:conn_", stdout)
        self.assertNotIn("sk-test", stdout)
        connection_id = _connection_id(stdout)
        self.assertEqual(
            vault.revealed_calls(),
            (("store", f"os:{connection_id}.api_key", "sk-test"),),
        )

    def _assert_secret_rejected(self, args: list[str], raw_token: str) -> None:
        code, stdout, stderr = self.run_cli(args)
        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertNotIn(raw_token, stdout + stderr)

    def _assert_onboard_rejected(self, raw_token: str, *suffix: str) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            source = conformance_plugin_directory("provider.openai").parent
            args = _onboard_args(Path(tmpdir) / ".branespace", source)
            self._assert_secret_rejected([*args, *suffix], raw_token)

    def test_connections_onboard_parser_errors_do_not_echo_mistaken_secret_argv(
        self,
    ) -> None:
        raw_token = "sk-parser-raw-token"
        self._assert_onboard_rejected(raw_token, "--secret-values-json-stdin", raw_token)

    def test_connections_onboard_inline_stdin_flag_value_does_not_echo_secret(
        self,
    ) -> None:
        raw_token = "sk-inline-raw-token"
        for flag in ("--secret-values-json-stdin", "--secret-values-json"):
            with self.subTest(flag=flag):
                self._assert_onboard_rejected(raw_token, f"{flag}={raw_token}")

    def test_secrets_store_update_delete_read_values_from_stdin_without_echoing_them(
        self,
    ) -> None:
        secret_ref = "os:cli.api_key"
        vault = RecordingSecretVault()
        with (
            self.initialized_cli_home() as home,
            patch(
                "branespace.app.services.governance.secrets.composition.default_secret_vault_registry",
                return_value=vault,
            ),
        ):
            for action, value, message, event in (
                ("store", "sk-store", "Stored secret", "kernel.secret.stored"),
                ("update", "sk-update", "Updated secret", "kernel.secret.updated"),
                ("delete", None, "Deleted secret", "kernel.secret.deleted"),
            ):
                args = ["secrets", action, "--home", str(home), "--secret-ref", secret_ref]
                if value is None:
                    stdout = self.assert_cli_success(args)
                else:
                    with patch("sys.stdin", io.StringIO(value)):
                        stdout = self.assert_cli_success([*args, "--secret-value-stdin"])
                self.assertIn(message, stdout)
                self.assertIn(f"secret_ref: {secret_ref}", stdout)
                self.assertIn("namespace: os", stdout)
                self.assertIn(f"event_type: {event}", stdout)
                self.assertNotIn("sk-store", stdout)
                self.assertNotIn("sk-update", stdout)

        self.assertEqual(
            vault.revealed_calls(),
            (
                ("store", secret_ref, "sk-store"),
                ("update", secret_ref, "sk-update"),
                ("delete", secret_ref, None),
            ),
        )

    def test_secrets_parser_errors_do_not_echo_mistaken_secret_argv(self) -> None:
        raw_token = "sk-parser-raw-token"
        self._assert_secret_rejected(
            [
                "secrets",
                "store",
                "--secret-ref",
                "os:cli.api_key",
                "--secret-value-stdin",
                raw_token,
            ],
            raw_token,
        )

    def test_secrets_inline_stdin_flag_values_do_not_echo_secret(self) -> None:
        raw_token = "sk-inline-raw-token"
        for action in ("store", "update"):
            for flag in ("--secret-value-stdin", "--secret-value"):
                with self.subTest(action=action, flag=flag):
                    self._assert_secret_rejected(
                        [
                            "secrets",
                            action,
                            "--secret-ref",
                            "os:cli.api_key",
                            f"{flag}={raw_token}",
                        ],
                        raw_token,
                    )

    def test_connections_update_disable_delete_lifecycle_escapes_strings(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = self._init_openai(app_home)
            connection_id = self._create_openai_connection(
                app_home, plugin_source_root, settings_json="{}"
            )

            update_stdout = self.assert_cli_success(
                [
                    "connections",
                    "update",
                    connection_id,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--display-name",
                    "OpenAI\nteam",
                    "--settings-json",
                    '{"organization_id":"org_456\\nadmin"}',
                    "--secret-refs-json",
                    '{"api_key":"os:openai.team"}',
                ]
            )
            for action, expected, status in (
                ("disable", "Disabled connection", "disabled"),
                ("delete", "Deleted connection", "deleted"),
                ("inspect", connection_id, "deleted"),
            ):
                stdout = self.assert_cli_success(
                    ["connections", action, connection_id, "--home", str(app_home)]
                )
                self.assertIn(expected, stdout)
                self.assertIn(f"status: {status}", stdout)
                self.assertIn('display_name: "OpenAI\\nteam"', stdout)

        self.assertIn('Updated connection: "OpenAI\\nteam"', update_stdout)
        self.assertIn('display_name: "OpenAI\\nteam"', update_stdout)
        self.assertIn("status: active", update_stdout)
        self.assertIn('  "organization_id": "org_456\\nadmin"', update_stdout)
        self.assertIn('  "api_key": "os:openai.team"', update_stdout)
        self.assertNotIn("\nteam", update_stdout)
        self.assertNotIn("\nadmin", update_stdout)

    def test_connection_json_map_output_escapes_keys_and_values(self) -> None:
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            print_json_map("settings", {"organization\nid": "org_456\nadmin"})

        output = stdout.getvalue()
        self.assertIn('  "organization\\nid": "org_456\\nadmin"', output)
        self.assertNotIn("\nid", output)
        self.assertNotIn("\nadmin", output)

    def test_connections_create_rejects_invalid_json(self) -> None:
        with self.initialized_cli_home() as app_home:
            code, stdout, stderr = self.run_cli(
                [
                    "connections",
                    "create",
                    "--home",
                    str(app_home),
                    "--connection-type-id",
                    "ai.branespace.provider.openai.connection.account",
                    "--display-name",
                    "OpenAI personal",
                    "--settings-json",
                    "{",
                    "--secret-refs-json",
                    "{}",
                ]
            )

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("settings-json must be a JSON object", stderr)


if __name__ == "__main__":
    unittest.main()
