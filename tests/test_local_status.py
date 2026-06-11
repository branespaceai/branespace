from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.status import local_kernel_status
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
    load_migrations,
    run_migrations,
)
from branespace.kernel.domain.status import StatusState


class LocalNodeStatusProbeTests(unittest.TestCase):
    def test_outdated_kernel_migrations_make_status_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            with closing(connect_database(database_path(app_home))) as connection:
                run_migrations(connection, load_migrations()[:-1])

            status = local_kernel_status(app_home)
            migrations = check_named(status.checks, "migrations")

        self.assertFalse(status.healthy)
        self.assertEqual(migrations.state, StatusState.FAIL)
        self.assertIn("expected 0008", migrations.detail)

    def test_kernel_migration_checksum_drift_makes_status_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    "UPDATE kernel_migrations SET checksum = ? WHERE version = ?",
                    ("bad-checksum", "0008"),
                )

            status = local_kernel_status(app_home)
            migrations = check_named(status.checks, "migrations")

        self.assertFalse(status.healthy)
        self.assertEqual(migrations.state, StatusState.FAIL)
        self.assertIn("checksum mismatch", migrations.detail)


def check_named(checks, name: str):
    for check in checks:
        if check.name == name:
            return check
    raise AssertionError(f"status check not found: {name}")


if __name__ == "__main__":
    unittest.main()
