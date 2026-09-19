"""0047 preserves dependent live computer rows and retries only a rolled-back migration."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from tests.system.substrate.persistence import test_database_migrations as fixture

_TABLES = (
    "jobs",
    "runs",
    "moves",
    "events",
    "agent_run_sequential_delegations",
    "agent_run_sequential_supervised_challenges",
    "agent_run_sequential_move_prefixes",
    "agent_run_sequential_computer_operations",
    "agent_run_sequential_computer_operation_approvals",
    "computer_execution_physical_resource_reservations",
    "scoped_permission_grants",
)


def snapshot(connection):
    return {
        table: tuple(
            tuple(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")
        )
        for table in _TABLES
    }


def schema(connection):
    return tuple(
        tuple(row)
        for row in connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
    )


class FunctionToolSessionMigrationTests(unittest.TestCase):
    def test_populated_upgrade_rolls_back_completely_then_preserves_rows_constraints_and_reservations(
        self,
    ):
        migrations = load_migrations()
        before = tuple(item for item in migrations if item.version < "0047")
        through = tuple(item for item in migrations if item.version <= "0047")
        helpers = fixture.DatabaseMigrationTests
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "upgrade.sqlite3"
            with closing(connect_database(path)) as connection:
                run_migrations(connection, before)
                helpers._insert_sequential_challenge_fixture(
                    connection,
                    identity_base=1000,
                    execution_profile="agent.run.sequential.trusted_host.v1",
                    request_schema_id="agent.run.request.v1",
                )
                for identity, digit in ((2100, "3"), (2110, "7")):
                    helpers._insert_sequential_delegation_fixture(
                        connection,
                        identity_base=identity,
                        execution_profile="agent.run.sequential.trusted_host.v1",
                        physical_resource_digit=digit,
                    )
                helpers._insert_sequential_approval_fixture(connection, identity_base=2100)
                helpers._insert_sequential_operation_fixture(
                    connection, identity_base=2110, physical_resource_digit="7"
                )
                connection.commit()
                preserved, old_schema, ledger = (
                    snapshot(connection),
                    schema(connection),
                    applied_migrations(connection),
                )
                self.assertEqual(
                    len(preserved["computer_execution_physical_resource_reservations"]), 1
                )
                self.assertEqual(
                    len(preserved["agent_run_sequential_computer_operation_approvals"]), 1
                )
                broken = replace(
                    through[-1],
                    sql=through[-1].sql + "\nSELECT * FROM missing_migration_fixture;\n",
                )
                with self.assertRaises(MigrationError):
                    run_migrations(connection, (*before, broken))
                self.assertEqual(snapshot(connection), preserved)
                self.assertEqual(schema(connection), old_schema)
                self.assertEqual(applied_migrations(connection), ledger)
                self.assertFalse(connection.in_transaction)
                self.assertEqual(run_migrations(connection, through), 1)
                self.assertEqual(snapshot(connection), preserved)
                self.assertEqual(
                    tuple(
                        row
                        for row in schema(connection)
                        if row[1] != "agent_run_sequential_delegations"
                    ),
                    tuple(
                        row for row in old_schema if row[1] != "agent_run_sequential_delegations"
                    ),
                )
                self.assertEqual(run_migrations(connection, through), 0)
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

            with closing(connect_database(path)) as connection:
                self.assertEqual(snapshot(connection), preserved)
                for ordinal, profile in enumerate(
                    (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE), 1
                ):
                    helpers._insert_sequential_delegation_fixture(
                        connection,
                        identity_base=3000 + ordinal * 100,
                        execution_profile=profile,
                        physical_resource_digit=str(ordinal),
                    )
                connection.commit()
                with self.assertRaises(sqlite3.IntegrityError), connection:
                    helpers._insert_sequential_delegation_fixture(
                        connection,
                        identity_base=4000,
                        execution_profile="agent.run.sequential.conversation_function_tools_trusted_host.v2",
                    )
                with self.assertRaisesRegex(sqlite3.IntegrityError, "durable"), connection:
                    connection.execute("DELETE FROM agent_run_sequential_delegations")
                with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"), connection:
                    connection.execute(
                        "UPDATE agent_run_sequential_delegations "
                        "SET delegation_scope_digest = ?, revision = revision + 1",
                        ("sha256:" + "e" * 64,),
                    )
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
