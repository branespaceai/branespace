from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from branespace.kernel.ports.extensions.runtime import RuntimeAllocation
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

if __name__ == "__main__":
    unittest.main()


class InitialMoveContract:
    def selected(self):
        provider = self.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(session.admitted_history)
        return provider, history

    def start(self, session, scope, allocation):
        result = session.runtime_commands.initialize_first_move(
            allocation,
            scope=scope,
            job_type="fixture.job",
            move_type="fixture.move",
            job_payload={"marker": "雪"},
            move_payload={"choice": [3, 7]},
            job_actor="fixture.submitter",
            run_actor="fixture.worker",
        )
        self.assertIs(result, True)

    def test_ambiguous_run_inventory_keeps_the_individual_read_path(self):
        provider, history = self.selected()
        allocation = RuntimeAllocation()
        with (
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            self.start(session, scope, allocation)
            session.runtime_commands.create_run_in_current_transaction(
                scope=scope, job_id=allocation.job.id, actor_id="fixture.submitter"
            )
            self.assertIs(session.runtime.single_move_rows(allocation.job.id), NotImplemented)
            missing = session.runtime.single_move_rows(str(uuid4()))
            self.assertEqual((missing.move, missing.run, missing.job), (None, None, None))


class SQLiteInitialMoveTests(InitialMoveContract, unittest.TestCase):
    def provider(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        return sqlite_storage_provider(initialized_home(Path(directory)))


class PostgreSQLInitialMoveTests(InitialMoveContract, PostgreSQLRestoreFixture):
    def test_compound_savepoint_rolls_back_and_returns_the_same_writer_transport(self):
        provider = self.provider()
        with provider.session() as session, session.transaction():
            lease = session._connection._lease
            native = lease.connection
            with (
                self.assertRaisesRegex(ValueError, "discard fragment"),
                session.transactions.savepoint(),
            ):
                discarded = session.events.append(
                    event_type="fixture.savepoint", actor_id=None, source="fixture", payload={}
                )
                raise ValueError("discard fragment")
            with session.transactions.savepoint():
                kept = session.events.append(
                    event_type="fixture.savepoint", actor_id=None, source="fixture", payload={}
                )
            self.assertFalse(lease.discarded)
        with provider.session() as session, session.transaction():
            self.assertIs(session._connection._lease.connection, native)
            self.assertIsNone(session.events.get_event(discarded.id))
            self.assertEqual(session.events.get_event(kept.id), kept)


class MySQLInitialMoveTests(InitialMoveContract, MySQLRestoreFixture):
    pass


class SQLServerInitialMoveTests(InitialMoveContract, SQLServerRestoreFixture):
    pass


class OracleInitialMoveTests(InitialMoveContract, OracleRestoreFixture):
    pass
