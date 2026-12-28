from __future__ import annotations

import os
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.web_shell.processes import WebShellLaunchError
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    MIGRATION_TABLE,
    connect_database,
    database_path,
)
from tests.support.substrate.cli import (
    LocalCliTestCase,
    lifecycle_records_and_event_types,
    plugin_source_args,
    write_manifest,
)


class BranespaceCliTests(LocalCliTestCase):
    def _assert_maintenance_required(self, app_home: Path) -> None:
        with patch("branespace.app.cli.main.run_server", return_value=0) as run_server:
            code, stdout, stderr = self.run_cli(["serve", "--home", str(app_home)])

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("Selected Core schema requires explicit maintenance", stderr)
        self.assertNotIn("branespace init", stderr)
        run_server.assert_not_called()

    def _rejected_shell_url(self, app_home: Path, shell_url: str) -> tuple[str, str]:
        code, stdout, stderr = self.run_cli(
            ["serve", "--home", str(app_home), "--shell-url", shell_url]
        )
        self.assertEqual(code, 1)
        self.assertIn("Starting Branespace HTTP server", stdout)
        self.assertIn("shell_url", stderr)
        self.assertNotIn("Traceback", stderr)
        return stdout, stderr

    def test_init_leaves_an_unknown_existing_home_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            app_home = Path(temporary) / "selected"
            if os.name == "nt":
                from branespace.bootstrap.windows.custody import create_private_directory

                create_private_directory(app_home)
            else:
                app_home.mkdir(mode=0o755)
            unknown = app_home / ".unrelated"
            unknown.write_bytes(b"retain")
            mode = app_home.stat().st_mode
            code, _, _ = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(code, 1)
            self.assertEqual(list(app_home.iterdir()), [unknown])
            self.assertEqual(unknown.read_bytes(), b"retain")
            self.assertEqual(app_home.stat().st_mode, mode)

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

    def test_serve_refuses_changed_migration_history_before_server_composition(self) -> None:
        with self.initialized_cli_home() as app_home:
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    f"UPDATE {MIGRATION_TABLE} SET checksum = ? WHERE version = '0024'",
                    ("0" * 64,),
                )

            self._assert_maintenance_required(app_home)

    def test_serve_does_not_offer_init_for_an_unexpected_migration(self) -> None:
        with self.initialized_cli_home() as app_home:
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    f"""
                    INSERT INTO {MIGRATION_TABLE} (version, name, checksum)
                    VALUES ('9999', 'unknown_future', ?)
                    """,
                    ("f" * 64,),
                )

            self._assert_maintenance_required(app_home)

    def test_serve_does_not_offer_init_for_an_interior_migration_hole(self) -> None:
        with self.initialized_cli_home() as app_home:
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(f"DELETE FROM {MIGRATION_TABLE} WHERE version = '0022'")

            self._assert_maintenance_required(app_home)

    def test_serve_stale_installed_release_guidance_does_not_enable_or_activate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            plugin_id = "ai.branespace.fixture.disabled_provider"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(manifest_path, plugin_id=plugin_id, version="0.1.9")
            self.run_cli(["init", "--home", str(app_home)])
            install_code, _, install_stderr = self.run_cli(
                plugin_source_args("install", app_home, plugin_source_root, plugin_id)
            )
            self.assertEqual(install_code, 0)
            self.assertEqual(install_stderr, "")
            before_records_and_events = lifecycle_records_and_event_types(app_home)
            write_manifest(manifest_path, plugin_id=plugin_id, version="0.1.11")

            with patch("branespace.app.cli.main.run_server", return_value=0):
                code, _, stderr = self.run_cli(
                    [
                        "serve",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(plugin_source_root),
                    ]
                )

            self.assertEqual(code, 0)
            self.assertIn(f"{plugin_id}: installed 0.1.9, source 0.1.11", stderr)
            self.assertIn(f"plugins install {plugin_id}", stderr)
            self.assertNotIn(f"plugins enable {plugin_id}", stderr)
            self.assertNotIn(f"plugins activate {plugin_id}", stderr)
            self.assertEqual(
                lifecycle_records_and_event_types(app_home),
                before_records_and_events,
            )

    def test_serve_command_rejects_malformed_shell_url_without_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)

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

                    stdout, stderr = self._rejected_shell_url(app_home, shell_url)
                    self.assertNotIn(shell_url, stdout + stderr)
                    self.assertNotIn("example.com", stdout + stderr)
                    self.assertNotIn("192.168.1.10", stdout + stderr)
                    self.assertNotIn("0.0.0.0", stdout + stderr)
                    self.assertNotIn("bad", stdout + stderr)
                    self.assertNotIn("branespace_handoff", stdout + stderr)
                    self.assertNotIn("handoff-secret", stdout + stderr)
                    self.assertNotIn("local-secret", stdout + stderr)
                    self.assertTrue(app_home.exists())

    def test_serve_command_reports_supervised_startup_failure_without_traceback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)

            with patch(
                "branespace.app.runtime.web_shell.development_supervisor.run_development_server",
                side_effect=WebShellLaunchError(
                    "development Core could not become ready; launch stopped."
                ),
            ):
                code, stdout, stderr = self.run_cli(
                    ["serve", "--home", str(app_home), "--shell-url", "http://127.0.0.1:5173/"]
                )

            self.assertEqual(code, 1)
            self.assertIn("Starting Branespace HTTP server", stdout)
            self.assertIn("development Core could not become ready", stderr)
            self.assertNotIn("Traceback", stderr)
            self.assertNotIn("bad code", stdout + stderr)
            self.assertNotIn("branespace_handoff", stdout + stderr)
            self.assertNotIn("local-secret", stdout + stderr)
            self.assertTrue(app_home.exists())


if __name__ == "__main__":
    unittest.main()
