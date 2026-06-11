from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.status import local_kernel_status
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    Migration,
    connect_database,
    database_path,
    initialize_database,
    run_migrations,
)
from branespace.kernel.domain.status import StatusState


class LocalNodeStatusProbeTests(unittest.TestCase):
    def test_retired_kernel_migration_history_makes_status_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            retired_migration = Migration(
                version="0002",
                name="events",
                sql="SELECT 1;",
            )

            with closing(connect_database(database_path(app_home))) as connection:
                run_migrations(connection, [retired_migration])

            status = local_kernel_status(app_home)
            migrations = check_named(status.checks, "migrations")

        self.assertFalse(status.healthy)
        self.assertEqual(migrations.state, StatusState.FAIL)
        self.assertIn("unexpected migration 0002", migrations.detail)

    def test_kernel_migration_checksum_drift_makes_status_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    "UPDATE kernel_migrations SET checksum = ? WHERE version = ?",
                    ("bad-checksum", "0001"),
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
