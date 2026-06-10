from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.bootstrap.home.paths import BRANESPACE_HOME_DIRS, ensure_home, resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DEFAULT_DB_FILENAME,
    MIGRATION_TABLE,
    database_path,
)


class BranespaceCliTests(unittest.TestCase):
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

            code, stdout, stderr = self.run_cli(["doctor", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertIn("not initialized", stdout)
            self.assertIn("Required Python: 3.14", stdout)
            expected_target = "supported" if sys.version_info[:2] == (3, 14) else "unsupported"
            self.assertIn(f"Python target: {expected_target}", stdout)
            self.assertIn("Virtual environment:", stdout)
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
            self.assertIn("migrations: pass (7 applied, latest 0007)", stdout)
            self.assertIn("event ledger: pass", stdout)
            self.assertIn("brane registry: pass", stdout)
            self.assertIn("runtime tables: pass", stdout)
            self.assertIn("object store: pass", stdout)
            self.assertIn("feature plugins: pass (0 enabled)", stdout)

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
            self.assertIn("migrations: pass (7 applied, latest 0007)", stdout)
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
            )

    def run_cli(self, args: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()

        with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
            code = main(args)

        return code, stdout.getvalue(), stderr.getvalue()


if __name__ == "__main__":
    unittest.main()
