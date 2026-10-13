from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.presenters.rendering_values import print_json_map
from tests.support.plugins.catalog import conformance_plugin_directory
from tests.support.substrate.cli import (
    LocalCliTestCase,
    RecordingSecretVault,
)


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

    def test_connections_create_list_inspect_and_default_set(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = conformance_plugin_directory("provider.openai").parent
            connection_type_id = "ai.branespace.provider.openai.connection.account"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.provider.openai",
                plugin_source_root,
            )

            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "connections",
                    "create",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--connection-type-id",
                    connection_type_id,
                    "--display-name",
                    "OpenAI personal",
                    "--settings-json",
                    '{"organization_id":"org_123"}',
                    "--secret-refs-json",
                    '{"api_key":"os:openai.personal"}',
                    "--actor-id",
                    "user",
                ]
            )

            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            self.assertEqual(create_stderr, "")
            self.assertIn("Created connection", create_stdout)
            connection_id_line = next(
                line for line in create_stdout.splitlines() if line.startswith("connection_id: ")
            )
            connection_id = connection_id_line.removeprefix("connection_id: ")
            self.assertTrue(connection_id.startswith("conn_"))

            list_code, list_stdout, list_stderr = self.run_cli(
                ["connections", "list", "--home", str(app_home)]
            )
            inspect_code, inspect_stdout, inspect_stderr = self.run_cli(
                ["connections", "inspect", connection_id, "--home", str(app_home)]
            )
            default_code, default_stdout, default_stderr = self.run_cli(
                [
                    "connections",
                    "default-set",
                    "--home",
                    str(app_home),
                    "--connection-type-id",
                    connection_type_id,
                    "--connection-id",
                    connection_id,
                    "--actor-id",
                    "user",
                ]
            )

        self.assertEqual(list_code, 0, list_stdout + list_stderr)
        self.assertEqual(list_stderr, "")
        self.assertIn(connection_id, list_stdout)
        self.assertEqual(inspect_code, 0, inspect_stdout + inspect_stderr)
        self.assertEqual(inspect_stderr, "")
        self.assertIn(connection_id, inspect_stdout)
        self.assertIn("secret_refs:", inspect_stdout)
        self.assertIn('  "api_key": "os:openai.personal"', inspect_stdout)
        self.assertEqual(default_code, 0, default_stdout + default_stderr)
        self.assertEqual(default_stderr, "")
        self.assertIn(connection_id, default_stdout)

    def test_connections_onboard_reads_secret_values_from_stdin_and_does_not_echo_them(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = conformance_plugin_directory("provider.openai").parent
            connection_type_id = "ai.branespace.provider.openai.connection.account"
            vault = RecordingSecretVault()
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.provider.openai",
                plugin_source_root,
            )

            with (
                patch(
                    "branespace.app.services.governance.secrets.composition.default_secret_vault_registry",
                    return_value=vault,
                ),
                patch("sys.stdin", io.StringIO('{"api_key":"sk-test"}')),
            ):
                code, stdout, stderr = self.run_cli(
                    [
                        "connections",
                        "onboard",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(plugin_source_root),
                        "--connection-type-id",
                        connection_type_id,
                        "--display-name",
                        "OpenAI personal",
                        "--settings-json",
                        "{}",
                        "--secret-values-json-stdin",
                    ]
                )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Created connection", stdout)
        self.assertIn("os:conn_", stdout)
        self.assertNotIn("sk-test", stdout + stderr)
        connection_id_line = next(
            line for line in stdout.splitlines() if line.startswith("connection_id: ")
        )
        connection_id = connection_id_line.removeprefix("connection_id: ")
        self.assertEqual(
            vault.revealed_calls(),
            (("store", f"os:{connection_id}.api_key", "sk-test"),),
        )

    def test_connections_onboard_parser_errors_do_not_echo_mistaken_secret_argv(
        self,
    ) -> None:
        raw_token = "sk-parser-raw-token"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            code, stdout, stderr = self.run_cli(
                [
                    "connections",
                    "onboard",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(conformance_plugin_directory("provider.openai").parent),
                    "--connection-type-id",
                    "ai.branespace.provider.openai.connection.account",
                    "--display-name",
                    "OpenAI personal",
                    "--settings-json",
                    "{}",
                    "--secret-values-json-stdin",
                    raw_token,
                ]
            )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertNotIn(raw_token, stdout + stderr)

    def test_connections_onboard_inline_stdin_flag_value_does_not_echo_secret(
        self,
    ) -> None:
        raw_token = "sk-inline-raw-token"
        stdin_flags = (
            f"--secret-values-json-stdin={raw_token}",
            f"--secret-values-json={raw_token}",
        )
        for stdin_flag in stdin_flags:
            with self.subTest(stdin_flag=stdin_flag), tempfile.TemporaryDirectory() as tmpdir:
                app_home = Path(tmpdir) / ".branespace"
                code, stdout, stderr = self.run_cli(
                    [
                        "connections",
                        "onboard",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(conformance_plugin_directory("provider.openai").parent),
                        "--connection-type-id",
                        "ai.branespace.provider.openai.connection.account",
                        "--display-name",
                        "OpenAI personal",
                        "--settings-json",
                        "{}",
                        stdin_flag,
                    ]
                )

                self.assertNotEqual(code, 0)
                self.assertEqual(stdout, "")
                self.assertNotIn(raw_token, stdout + stderr)

    def test_secrets_store_update_delete_read_values_from_stdin_without_echoing_them(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            secret_ref = "os:cli.api_key"
            vault = RecordingSecretVault()
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            with patch(
                "branespace.app.services.governance.secrets.composition.default_secret_vault_registry",
                return_value=vault,
            ):
                with patch("sys.stdin", io.StringIO("sk-store")):
                    store_code, store_stdout, store_stderr = self.run_cli(
                        [
                            "secrets",
                            "store",
                            "--home",
                            str(app_home),
                            "--secret-ref",
                            secret_ref,
                            "--secret-value-stdin",
                        ]
                    )
                with patch("sys.stdin", io.StringIO("sk-update")):
                    update_code, update_stdout, update_stderr = self.run_cli(
                        [
                            "secrets",
                            "update",
                            "--home",
                            str(app_home),
                            "--secret-ref",
                            secret_ref,
                            "--secret-value-stdin",
                        ]
                    )
                delete_code, delete_stdout, delete_stderr = self.run_cli(
                    [
                        "secrets",
                        "delete",
                        "--home",
                        str(app_home),
                        "--secret-ref",
                        secret_ref,
                    ]
                )

        self.assertEqual(store_code, 0, store_stdout + store_stderr)
        self.assertEqual(store_stderr, "")
        self.assertIn("Stored secret", store_stdout)
        self.assertIn(f"secret_ref: {secret_ref}", store_stdout)
        self.assertIn("namespace: os", store_stdout)
        self.assertIn("event_type: kernel.secret.stored", store_stdout)
        self.assertNotIn("sk-store", store_stdout + store_stderr)

        self.assertEqual(update_code, 0, update_stdout + update_stderr)
        self.assertEqual(update_stderr, "")
        self.assertIn("Updated secret", update_stdout)
        self.assertIn(f"secret_ref: {secret_ref}", update_stdout)
        self.assertIn("namespace: os", update_stdout)
        self.assertIn("event_type: kernel.secret.updated", update_stdout)
        self.assertNotIn("sk-update", update_stdout + update_stderr)

        self.assertEqual(delete_code, 0, delete_stdout + delete_stderr)
        self.assertEqual(delete_stderr, "")
        self.assertIn("Deleted secret", delete_stdout)
        self.assertIn(f"secret_ref: {secret_ref}", delete_stdout)
        self.assertIn("namespace: os", delete_stdout)
        self.assertIn("event_type: kernel.secret.deleted", delete_stdout)
        self.assertNotIn("sk-store", delete_stdout + delete_stderr)
        self.assertNotIn("sk-update", delete_stdout + delete_stderr)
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
        code, stdout, stderr = self.run_cli(
            [
                "secrets",
                "store",
                "--secret-ref",
                "os:cli.api_key",
                "--secret-value-stdin",
                raw_token,
            ]
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertNotIn(raw_token, stdout + stderr)

    def test_secrets_inline_stdin_flag_values_do_not_echo_secret(self) -> None:
        raw_token = "sk-inline-raw-token"
        cases = (
            ("store", f"--secret-value-stdin={raw_token}"),
            ("store", f"--secret-value={raw_token}"),
            ("update", f"--secret-value-stdin={raw_token}"),
            ("update", f"--secret-value={raw_token}"),
        )
        for subcommand, stdin_flag in cases:
            with self.subTest(subcommand=subcommand):
                code, stdout, stderr = self.run_cli(
                    [
                        "secrets",
                        subcommand,
                        "--secret-ref",
                        "os:cli.api_key",
                        stdin_flag,
                    ]
                )

                self.assertNotEqual(code, 0)
                self.assertEqual(stdout, "")
                self.assertNotIn(raw_token, stdout + stderr)

    def test_connections_update_disable_delete_lifecycle_escapes_strings(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = conformance_plugin_directory("provider.openai").parent
            connection_type_id = "ai.branespace.provider.openai.connection.account"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.provider.openai",
                plugin_source_root,
            )
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "connections",
                    "create",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--connection-type-id",
                    connection_type_id,
                    "--display-name",
                    "OpenAI personal",
                    "--settings-json",
                    "{}",
                    "--secret-refs-json",
                    '{"api_key":"os:openai.personal"}',
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            self.assertEqual(create_stderr, "")
            connection_id_line = next(
                line for line in create_stdout.splitlines() if line.startswith("connection_id: ")
            )
            connection_id = connection_id_line.removeprefix("connection_id: ")

            update_code, update_stdout, update_stderr = self.run_cli(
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
            disable_code, disable_stdout, disable_stderr = self.run_cli(
                ["connections", "disable", connection_id, "--home", str(app_home)]
            )
            delete_code, delete_stdout, delete_stderr = self.run_cli(
                ["connections", "delete", connection_id, "--home", str(app_home)]
            )
            inspect_code, inspect_stdout, inspect_stderr = self.run_cli(
                ["connections", "inspect", connection_id, "--home", str(app_home)]
            )

        self.assertEqual(update_code, 0, update_stdout + update_stderr)
        self.assertEqual(update_stderr, "")
        self.assertIn('Updated connection: "OpenAI\\nteam"', update_stdout)
        self.assertIn('display_name: "OpenAI\\nteam"', update_stdout)
        self.assertIn("status: active", update_stdout)
        self.assertIn('  "organization_id": "org_456\\nadmin"', update_stdout)
        self.assertIn('  "api_key": "os:openai.team"', update_stdout)
        self.assertNotIn("\nteam", update_stdout)
        self.assertNotIn("\nadmin", update_stdout)

        self.assertEqual(disable_code, 0, disable_stdout + disable_stderr)
        self.assertEqual(disable_stderr, "")
        self.assertIn("Disabled connection", disable_stdout)
        self.assertIn("status: disabled", disable_stdout)
        self.assertIn('display_name: "OpenAI\\nteam"', disable_stdout)

        self.assertEqual(delete_code, 0, delete_stdout + delete_stderr)
        self.assertEqual(delete_stderr, "")
        self.assertIn("Deleted connection", delete_stdout)
        self.assertIn("status: deleted", delete_stdout)
        self.assertIn('display_name: "OpenAI\\nteam"', delete_stdout)

        self.assertEqual(inspect_code, 0, inspect_stdout + inspect_stderr)
        self.assertEqual(inspect_stderr, "")
        self.assertIn(connection_id, inspect_stdout)
        self.assertIn("status: deleted", inspect_stdout)
        self.assertIn('display_name: "OpenAI\\nteam"', inspect_stdout)

    def test_connection_json_map_output_escapes_keys_and_values(self) -> None:
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            print_json_map("settings", {"organization\nid": "org_456\nadmin"})

        output = stdout.getvalue()
        self.assertIn('  "organization\\nid": "org_456\\nadmin"', output)
        self.assertNotIn("\nid", output)
        self.assertNotIn("\nadmin", output)

    def test_connections_create_rejects_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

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
