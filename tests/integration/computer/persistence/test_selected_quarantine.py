"""Actual canonical direct-computer evidence read by the native PostgreSQL owner.

SQLite's existing effect-free persistence owners produce the fixture facts. This
copies that closed evidence into a disposable namespace; it does not enable a
PostgreSQL computer execution writer.
"""

from unittest.mock import patch
from uuid import UUID

from branespace.app.services.computer_executions.direct.queries import (
    ComputerExecutionQueryUnavailableError,
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.kernel.ports.computer.computer_executions import ComputerExecutionPersistenceError
from tests.integration.substrate.restore.native import fixture
from tests.support.computer.persistence import sqlite as evidence

TABLES = (
    "computer_supervised_challenges",
    "computer_supervised_authorities",
    "computer_execution_operations",
    "agent_run_sequential_computer_operations",
    "computer_execution_physical_resource_reservations",
)


class PostgreSQLSelectedQuarantineTests(fixture.PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.evidence = evidence._ComputerExecutionSQLiteFixtureMixin()
        self.evidence.assertEqual = self.assertEqual
        self.evidence.setUp()
        self.addCleanup(self.evidence.tearDown)

    def operation(self, identity=801):
        approved = self.evidence._approve(
            self.evidence._prepare(evidence._prepared_challenge(identity)),
            now=evidence.ONE_MINUTE_LATER,
        )
        return self.evidence._record_intent(
            approved,
            authority_id=evidence._uuid(identity * 1000 + 1),
            operation_id=evidence._uuid(identity * 1000 + 2),
            recorded_at=evidence.ONE_MINUTE_LATER,
        )[2:]

    def publish(self, *, omit_operation=False):
        from psycopg import sql

        with self.provider(operator=True).session() as session, session.transaction():
            for event in self.evidence.events.list_events():
                with patch(
                    "branespace.data_layer.postgresql.substrate.events.uuid.uuid4",
                    return_value=UUID(event.id),
                ):
                    session.events.append(
                        event_type=event.event_type,
                        actor_id=event.actor_id,
                        source=event.source,
                        payload=event.payload,
                    )
            for table in TABLES:
                if omit_operation and table == "computer_execution_operations":
                    continue
                for row in self.evidence.connection.execute(f"SELECT * FROM {table}").fetchall():
                    names = row.keys()
                    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                        sql.Identifier(table),
                        sql.SQL(",").join(map(sql.Identifier, names)),
                        sql.SQL(",").join(sql.Placeholder() for _ in names),
                    )
                    session._connection.execute(statement, tuple(row))

    def read(self):
        return durable_quarantined_computer_resource_lock_ids(
            home=None, storage_provider=self.provider()
        )

    def test_unresolved_intent_is_quarantined_and_real_terminal_releases(self):
        operation, intent = self.operation()
        self.evidence._terminalize(operation, intent, recorded_at=evidence.TWO_MINUTES_LATER)
        unresolved, _ = self.operation(802)
        self.publish()
        self.assertEqual(self.read(), (unresolved.physical_resource_lock_id,))
        self.assertEqual(
            self.read(), self.evidence.store.list_quarantining_physical_resource_lock_ids()
        )

    def test_lost_projection_retains_canonical_quarantine(self):
        operation, _ = self.operation()
        self.publish(omit_operation=True)
        self.assertEqual(self.read(), (operation.physical_resource_lock_id,))

    def test_corrupt_terminal_cannot_release_canonical_quarantine(self):
        operation, intent = self.operation()
        self.evidence._terminalize(operation, intent, recorded_at=evidence.TWO_MINUTES_LATER)
        self.evidence.connection.execute(
            "UPDATE computer_execution_operations SET provider_outcome='completed'"
        )
        self.publish()
        self.assertEqual(self.read(), (operation.physical_resource_lock_id,))

    def test_orphan_projection_fails_closed_in_supplied_store(self):
        operation, _ = self.operation()
        # Omit canonical event only in the deliberately damaged disposable copy.
        from psycopg import sql

        with self.provider(operator=True).session() as session, session.transaction():
            for table in TABLES:
                for row in self.evidence.connection.execute(f"SELECT * FROM {table}"):
                    session._connection.execute(
                        sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                            sql.Identifier(table),
                            sql.SQL(",").join(map(sql.Identifier, row.keys())),
                            sql.SQL(",").join(sql.Placeholder() for _ in range(len(row))),
                        ),
                        tuple(row),
                    )
        with (
            self.provider().session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(ComputerExecutionPersistenceError),
        ):
            session.computer_quarantine.list_quarantining_physical_resource_lock_ids()
        with self.assertRaises(ComputerExecutionQueryUnavailableError):
            self.read()
        self.assertTrue(operation.operation_id)
