from __future__ import annotations

import sqlite3
import unittest

from branespace.data_layer.sqlite.database.manager import load_migrations
from tests.support.computer.persistence.sqlite import _ComputerExecutionSQLiteFixtureMixin


class SequentialRunComputerReservationMigrationTests(
    _ComputerExecutionSQLiteFixtureMixin,
    unittest.TestCase,
):
    def test_migration_backfills_only_unresolved_direct_operations(self) -> None:
        migrations = load_migrations()
        self.assertIn("0013", {migration.version for migration in migrations})
        applied = self.connection.execute(
            "SELECT version FROM kernel_migrations ORDER BY version"
        ).fetchall()
        self.assertIn("0013", {row["version"] for row in applied})
        release_trigger = self.connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?",
            ("computer_execution_run_delegated_reservation_release",),
        ).fetchone()
        self.assertIsNotNone(release_trigger)
        assert release_trigger is not None
        self.assertIn("reserved_at = OLD.created_at", release_trigger["sql"])
        tables = {
            row["name"]
            for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        self.assertIn("agent_run_sequential_computer_operation_approvals", tables)
        self.assertIn("agent_run_sequential_computer_operations", tables)
        self.assertIn("computer_execution_physical_resource_reservations", tables)

        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        try:
            connection.executescript(
                """
                CREATE TABLE computer_execution_operations (
                    schema_id TEXT NOT NULL,
                    operation_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    physical_resource_lock_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                INSERT INTO computer_execution_operations VALUES
                    (
                        'computer.execute.operation_record.v1',
                        '00000000-0000-4000-8000-000000000001',
                        'intent_recorded',
                        'sha256:1111111111111111111111111111111111111111111111111111111111111111',
                        '2026-07-26T12:00:00Z'
                    ),
                    (
                        'computer.execute.operation_record.v1',
                        '00000000-0000-4000-8000-000000000002',
                        'terminal_recorded',
                        'sha256:2222222222222222222222222222222222222222222222222222222222222222',
                        '2026-07-26T12:00:00Z'
                    );
                """
            )
            migration = next(item for item in migrations if item.version == "0013")
            connection.executescript(migration.sql)
            rows = connection.execute(
                """
                SELECT physical_resource_lock_id, operation_schema_id, operation_id
                FROM computer_execution_physical_resource_reservations
                ORDER BY operation_id
                """
            ).fetchall()
        finally:
            connection.close()

        self.assertEqual(len(rows), 1)
        self.assertEqual(
            dict(rows[0]),
            {
                "physical_resource_lock_id": "sha256:" + ("1" * 64),
                "operation_schema_id": "computer.execute.operation_record.v1",
                "operation_id": "00000000-0000-4000-8000-000000000001",
            },
        )


if __name__ == "__main__":
    unittest.main()
