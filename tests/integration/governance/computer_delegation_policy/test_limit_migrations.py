"""Forward widening preserves live and historical computer authority verbatim."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
)
from tests.system.substrate.persistence.test_function_tool_session_migration import schema
from tests.system.substrate.persistence.test_optional_contextual_profile_migrations import (
    populate,
    snapshot,
)


class ComputerLimitMigrationTests(unittest.TestCase):
    def test_populated_upgrade_preserves_reservations_authority_and_rollback(self):
        with tempfile.TemporaryDirectory() as directory:
            connection = connect_database(Path(directory) / "upgrade.sqlite3")
            self.addCleanup(connection.close)
            migrations = load_migrations()
            base = tuple(item for item in migrations if item.version <= "0063")
            candidates = tuple(item for item in migrations if "0064" <= item.version <= "0066")
            self.assertEqual(len(candidates), 3)
            run_migrations(connection, base)
            populate(connection)
            expected = snapshot(connection)
            original_schema = schema(connection)
            self.assertTrue(expected["agent_run_sequential_computer_operation_approvals"])
            self.assertTrue(expected["agent_run_sequential_supervised_challenges"])
            self.assertTrue(expected["computer_execution_physical_resource_reservations"])
            self.assertEqual(
                connection.execute(
                    "SELECT state FROM agent_run_sequential_computer_operations"
                ).fetchone()[0],
                "intent_recorded",
            )
            applied = base
            for candidate in candidates:
                with self.subTest(version=candidate.version):
                    previous_schema = schema(connection)
                    ledger = applied_migrations(connection)
                    broken = replace(
                        candidate, sql=candidate.sql + "\nSELECT * FROM missing_rollback_probe;\n"
                    )
                    with self.assertRaises(MigrationError):
                        run_migrations(connection, (*applied, broken))
                    self.assertEqual(snapshot(connection), expected)
                    self.assertEqual(schema(connection), previous_schema)
                    self.assertEqual(applied_migrations(connection), ledger)
                    self.assertFalse(connection.in_transaction)
                    applied = (*applied, candidate)
                    self.assertEqual(run_migrations(connection, applied), 1)
                    self.assertEqual(snapshot(connection), expected)
                    self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
                    self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
            changed = {row[1] for row in schema(connection) if row not in original_schema}
            self.assertEqual(
                changed,
                {
                    "agent_run_sequential_delegations",
                    "agent_run_sequential_supervised_challenges",
                    "agent_run_sequential_computer_operations",
                    "agent_run_sequential_computer_operation_approvals",
                },
            )
            self.assertEqual(
                tuple(row for row in schema(connection) if row[1] not in changed),
                tuple(row for row in original_schema if row[1] not in changed),
            )
            self.assertEqual(run_migrations(connection, applied), 0)
