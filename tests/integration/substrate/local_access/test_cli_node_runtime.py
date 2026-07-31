from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.bootstrap.home.paths import BRANESPACE_HOME_DIRS, ensure_home, resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DEFAULT_DB_FILENAME,
    MIGRATION_TABLE,
    database_path,
)
from tests.support.substrate.cli import (
    LocalCliTestCase,
    expected_migration_status_line,
    write_manifest,
)


class BranespaceCliTests(LocalCliTestCase):
    def test_init_creates_expected_directories_and_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            code, stdout, stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(code, 0)
            self.assertIn(str(app_home), stdout)
            self.assertEqual(stderr, "")
            self.assertTrue(app_home.is_dir())
            for relative_dir in BRANESPACE_HOME_DIRS:
                self.assertTrue((app_home / relative_dir).is_dir(), relative_dir)
            self.assertTrue((app_home / "data" / DEFAULT_DB_FILENAME).is_file())
            self.assertIn("SQLite database initialized", stdout)
            self.assertIn(MIGRATION_TABLE, stdout)

    def test_init_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            first_code, _, _ = self.run_cli(["init", "--home", str(app_home)])
            second_code, stdout, stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(first_code, 0)
            self.assertEqual(second_code, 0)
            self.assertIn("already initialized", stdout)
            self.assertIn("Applied migrations: 0", stdout)
            self.assertEqual(stderr, "")

    def test_doctor_reports_missing_home_without_creating_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            with patch(
                "branespace.app.cli.main.tls_trust_store_status",
                return_value="available",
            ):
                code, stdout, stderr = self.run_cli(["doctor", "--home", str(app_home)])
            self.assertEqual(code, 0)
            self.assertIn("not initialized", stdout)
            self.assertIn("Required Python: 3.14", stdout)
            expected_target = "supported" if sys.version_info[:2] == (3, 14) else "unsupported"
            self.assertIn(f"Python target: {expected_target}", stdout)
            self.assertIn("Virtual environment:", stdout)
            self.assertIn("Python TLS trust store: available", stdout)
            self.assertEqual(stderr, "")
            self.assertFalse(app_home.exists())

    def test_doctor_reports_unavailable_python_tls_trust_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with patch(
                "branespace.app.cli.main.tls_trust_store_status",
                return_value="unavailable",
            ):
                code, stdout, stderr = self.run_cli(["doctor", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertIn("Python TLS trust store: unavailable", stdout)
            self.assertEqual(stderr, "")
            self.assertFalse(app_home.exists())

    def test_doctor_reports_blank_kernel_status_after_init(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(["doctor", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Kernel status: healthy", stdout)
            self.assertIn("database: pass", stdout)
            self.assertIn(expected_migration_status_line(), stdout)
            self.assertIn("event ledger: pass", stdout)
            self.assertIn("brane registry: pass", stdout)
            self.assertIn("runtime tables: pass", stdout)
            self.assertIn("object store: pass", stdout)
            self.assertIn(
                "source plugin manifests: pass (0 discovered, 0 invalid, 0 conflicts)", stdout
            )
            self.assertIn("installed plugins: pass (0 installed)", stdout)
            self.assertIn("enabled plugins: pass (0 enabled)", stdout)
            self.assertIn("permission grants: pass (0 active grants)", stdout)
            self.assertIn("activation preflight: pass (0 eligible, 0 blocked)", stdout)
            self.assertIn("activated plugins: pass (0 activated)", stdout)
            self.assertIn("runtime-loaded plugins: pass (0 runtime loaded)", stdout)
            self.assertIn(
                "declared capabilities: pass (0 declared (0 provides, 0 requires))", stdout
            )
            self.assertIn(
                "declared plugin contracts: pass "
                "(0 declared (0 brane types, 0 relation types, 0 event types, "
                "0 projections, 0 streams))",
                stdout,
            )
            self.assertIn("declared settings schemas: pass (0 declared)", stdout)
            self.assertIn("active capability providers: pass (0 active providers)", stdout)

    def test_doctor_reports_explicit_plugin_source_catalog_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
                provides=("fixture.echo",),
                brane_types=("fixture.conversation",),
                relation_types=("fixture.references",),
                event_types=("fixture.message.created",),
                projections=("fixture.conversation.list",),
                streams=("fixture.tokens",),
                settings_schema={"type": "object"},
            )
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "doctor",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Kernel status: healthy", stdout)
            self.assertIn(
                "source plugin manifests: pass (1 discovered, 0 invalid, 0 conflicts)", stdout
            )
            self.assertIn(
                "declared capabilities: pass (1 declared (1 provides, 0 requires))", stdout
            )
            self.assertIn(
                "declared plugin contracts: pass "
                "(5 declared (1 brane type, 1 relation type, 1 event type, "
                "1 projection, 1 stream))",
                stdout,
            )
            self.assertIn("declared settings schemas: pass (1 declared)", stdout)
            self.assertIn("active capability providers: pass (0 active providers)", stdout)

    def test_doctor_does_not_create_database_when_home_exists_without_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            db_path = database_path(app_home)
            self.assertFalse(db_path.exists())

            code, stdout, stderr = self.run_cli(["doctor", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Kernel status: unhealthy", stdout)
            self.assertIn("database: fail", stdout)
            self.assertIn("activation preflight: fail (database unavailable)", stdout)
            self.assertFalse(db_path.exists())

    def test_dev_prepares_local_home_database_and_reports_readiness(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(["dev", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertTrue(app_home.is_dir())
            self.assertTrue((app_home / "data" / DEFAULT_DB_FILENAME).is_file())
            self.assertIn("Branespace development home ready", stdout)
            self.assertIn("Kernel status: healthy", stdout)
            self.assertIn(expected_migration_status_line(), stdout)
            self.assertIn("branespace serve --home", stdout)

    def test_serve_command_wires_loopback_server_without_initializing_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with patch("branespace.app.cli.main.run_server") as run_server:
                run_server.return_value = 0
                code, stdout, stderr = self.run_cli(["serve", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertIn("Starting Branespace HTTP server", stdout)
            self.assertEqual(stderr, "")
            self.assertFalse(app_home.exists())
            run_server.assert_called_once_with(
                app_home=resolve_home(app_home),
                host="127.0.0.1",
                port=8765,
                plugin_source_roots=(),
                shell_launch_url=None,
            )

    def test_serve_command_passes_explicit_plugin_source_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"

            with patch("branespace.app.cli.main.run_server") as run_server:
                run_server.return_value = 0
                code, stdout, stderr = self.run_cli(
                    [
                        "serve",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(plugin_source_root),
                    ]
                )

            self.assertEqual(code, 0)
            self.assertIn("Starting Branespace HTTP server", stdout)
            self.assertEqual(stderr, "")
            run_server.assert_called_once_with(
                app_home=resolve_home(app_home),
                host="127.0.0.1",
                port=8765,
                plugin_source_roots=(plugin_source_root,),
                shell_launch_url=None,
            )

    def test_serve_command_forwards_shell_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            shell_url = "http://127.0.0.1:5173/?dev=1#old"

            with patch("branespace.app.cli.main.run_server") as run_server:
                run_server.return_value = 0
                code, stdout, stderr = self.run_cli(
                    [
                        "serve",
                        "--home",
                        str(app_home),
                        "--shell-url",
                        shell_url,
                    ]
                )

            self.assertEqual(code, 0)
            self.assertIn("Starting Branespace HTTP server", stdout)
            self.assertEqual(stderr, "")
            run_server.assert_called_once_with(
                app_home=resolve_home(app_home),
                host="127.0.0.1",
                port=8765,
                plugin_source_roots=(),
                shell_launch_url=shell_url,
            )

    def test_serve_command_reports_invalid_shell_url_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            for shell_url in (
                " ",
                " http://127.0.0.1:5173/",
                "http://127.0.0.1:5173/ ",
                "not-a-url",
                "://missing",
                "file:///tmp/index.html",
                "javascript:alert(1)",
                "http://127.0.0.1/",
                "https://localhost/",
                "http://[::1]/",
                "http://127.0.0.1:0/",
            ):
                with self.subTest(shell_url=shell_url):
                    code, stdout, stderr = self.run_cli(
                        [
                            "serve",
                            "--home",
                            str(app_home),
                            "--shell-url",
                            shell_url,
                        ]
                    )

                    self.assertEqual(code, 1)
                    self.assertIn("Starting Branespace HTTP server", stdout)
                    self.assertIn("shell_url", stderr)
                    self.assertNotIn("Traceback", stderr)
                    if shell_url.strip():
                        self.assertNotIn(shell_url, stderr)
                    self.assertNotIn("handoff-secret", stdout + stderr)
                    self.assertNotIn("local-secret", stdout + stderr)
                    self.assertFalse(app_home.exists())

    def test_serve_command_rejects_malformed_shell_url_without_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            for shell_url in (
                "http://exa mple.com/",
                "http://example.com/a b",
                "http://example.com:bad/path",
                "https://example.com/",
                "http://192.168.1.10:5173/",
                "http://0.0.0.0:5173/",
            ):
                with (
                    self.subTest(shell_url=shell_url),
                    patch("branespace.app.server.application.main.create_server_app") as create_app,
                    patch("uvicorn.run") as uvicorn_run,
                ):
                    create_app.return_value = object()
                    uvicorn_run.return_value = None

                    code, stdout, stderr = self.run_cli(
                        [
                            "serve",
                            "--home",
                            str(app_home),
                            "--shell-url",
                            shell_url,
                        ]
                    )

                    self.assertEqual(code, 1)
                    self.assertIn("Starting Branespace HTTP server", stdout)
                    self.assertIn("shell_url", stderr)
                    self.assertNotIn("Traceback", stderr)
                    self.assertNotIn(shell_url, stdout + stderr)
                    self.assertNotIn("example.com", stdout + stderr)
                    self.assertNotIn("192.168.1.10", stdout + stderr)
                    self.assertNotIn("0.0.0.0", stdout + stderr)
                    self.assertNotIn("bad", stdout + stderr)
                    self.assertNotIn("branespace_handoff", stdout + stderr)
                    self.assertNotIn("handoff-secret", stdout + stderr)
                    self.assertNotIn("local-secret", stdout + stderr)
                    self.assertFalse(app_home.exists())

    def test_serve_command_rejects_unsafe_shell_url_characters_without_leaks(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            cases = (
                ("nul", "http://127.0.0.1:5173/\x00"),
                ("escape", "http://127.0.0.1:5173/\x1b[31m"),
                ("delete", "http://127.0.0.1:5173/\x7f"),
                ("backslash", "http://example.com\\@evil.com/path"),
            )

            for label, shell_url in cases:
                with (
                    self.subTest(label=label),
                    patch("branespace.app.server.application.main.create_server_app") as create_app,
                    patch("uvicorn.run") as uvicorn_run,
                ):
                    create_app.return_value = object()
                    uvicorn_run.return_value = None

                    code, stdout, stderr = self.run_cli(
                        [
                            "serve",
                            "--home",
                            str(app_home),
                            "--shell-url",
                            shell_url,
                        ]
                    )

                    self.assertEqual(code, 1)
                    self.assertIn("Starting Branespace HTTP server", stdout)
                    self.assertIn("shell_url", stderr)
                    self.assertNotIn("Traceback", stderr)
                    self.assertNotIn("127.0.0.1", stderr)
                    self.assertNotIn("example.com", stderr)
                    self.assertNotIn("evil.com", stderr)
                    self.assertNotIn("branespace_handoff", stdout + stderr)
                    self.assertNotIn("handoff-secret", stdout + stderr)
                    self.assertNotIn("local-secret", stdout + stderr)
                    create_app.assert_not_called()
                    uvicorn_run.assert_not_called()
                    self.assertFalse(app_home.exists())

    def test_serve_command_reports_invalid_generated_handoff_code_without_traceback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with patch(
                "branespace.app.server.application.main.generate_shell_authority_handoff_code",
                return_value="bad code",
            ):
                code, stdout, stderr = self.run_cli(
                    [
                        "serve",
                        "--home",
                        str(app_home),
                        "--shell-url",
                        "http://127.0.0.1:5173/",
                    ]
                )

            self.assertEqual(code, 1)
            self.assertIn("Starting Branespace HTTP server", stdout)
            self.assertIn("handoff_code", stderr)
            self.assertNotIn("Traceback", stderr)
            self.assertNotIn("bad code", stdout + stderr)
            self.assertNotIn("branespace_handoff", stdout + stderr)
            self.assertNotIn("local-secret", stdout + stderr)
            self.assertFalse(app_home.exists())


if __name__ == "__main__":
    unittest.main()
