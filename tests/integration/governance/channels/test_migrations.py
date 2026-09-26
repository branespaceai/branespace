"""Upgrade populated local approval tables through the additive channel migrations."""

import unittest
from unittest.mock import patch

from branespace.data_layer.sqlite.agents.challenges.records import (
    CHALLENGE_COLUMNS,
    challenge_from_required_row,
    payload_values,
)
from branespace.data_layer.sqlite.database import manager
from tests.integration.agents.runs.sequential.computer import (
    test_operation_approval_sqlite_projection as fixture,
)
from tests.unit.agents.run_contracts import test_sequential_run_challenges as initial


class RemoteChannelMigrationTests(unittest.TestCase):
    def test_local_pending_approvals_and_run_survive_upgrade_without_new_events(self):
        migrations = manager.load_migrations()
        legacy = tuple(m for m in migrations if int(m.version) <= 71)
        f = fixture.SequentialComputerOperationApprovalSQLiteTests()
        with patch.object(manager, "load_migrations", return_value=legacy):
            f.setUp()
        self.addCleanup(f.tearDown)
        _, approval = fixture._prepared(f.active, ordinal=1)
        # Current stores require the new columns. Seed the closed legacy row
        # with the same already validated local payload, under its old triggers.
        columns = tuple(approval.payload)
        f.connection.execute(
            "INSERT INTO agent_run_sequential_computer_operation_approvals ("
            + ",".join(columns)
            + ") VALUES ("
            + ",".join("?" for _ in columns)
            + ")",
            tuple(approval.payload.values()),
        )
        _, _, _, challenge = initial._fixture()
        values = dict(zip(CHALLENGE_COLUMNS, payload_values(challenge.payload), strict=True))
        del values["remote_channel_json"]
        f.connection.execute(
            "INSERT INTO agent_run_sequential_supervised_challenges ("
            + ",".join(values)
            + ") VALUES ("
            + ",".join("?" for _ in values)
            + ")",
            tuple(values.values()),
        )
        before = tuple(
            tuple(row) for row in f.connection.execute("SELECT * FROM events ORDER BY sequence")
        )
        manager.run_migrations(f.connection, migrations)
        self.assertEqual(f.delegations.get(f.active.delegation_id), f.active)
        self.assertEqual(f.approvals.get_by_id(approval.approval_id), approval)
        row = f.connection.execute(
            "SELECT * FROM agent_run_sequential_supervised_challenges"
        ).fetchone()
        self.assertEqual(challenge_from_required_row(row), challenge)
        self.assertEqual(
            tuple(
                tuple(row) for row in f.connection.execute("SELECT * FROM events ORDER BY sequence")
            ),
            before,
        )
        self.assertEqual(f.connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(manager.run_migrations(f.connection, migrations), 0)
