from __future__ import annotations

import unittest

from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.support.computer.persistence.sqlite import (
    ONE_MINUTE_LATER,
    TWO_MINUTES_LATER,
    _ComputerExecutionSQLiteFixtureMixin,
    _prepared_challenge,
    _uuid,
)


class ComputerExecutionSQLiteTests(_ComputerExecutionSQLiteFixtureMixin, unittest.TestCase):
    def _record_approved_intent(self, identity: int):
        prepared = self._prepare(_prepared_challenge(identity))
        approved = self._approve(prepared, now=ONE_MINUTE_LATER)
        return self._record_intent(
            approved,
            authority_id=_uuid(identity * 1_000 + 1),
            operation_id=_uuid(identity * 1_000 + 2),
            recorded_at=ONE_MINUTE_LATER,
        )

    def test_intent_operation_round_trips_and_reconstructs_restart_quarantine(self) -> None:
        _, authority, operation, _ = self._record_approved_intent(50)
        self.assertEqual(self.store.get_authority(authority.authority_id), authority)
        self.assertEqual(self.store.get_operation(operation.operation_id), operation)

        self.connection.close()
        self.connection = connect_existing_database(database_path(self.app_home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLiteComputerExecutionStore(
            self.connection,
            transactions=self.transactions,
        )
        self.events = SQLiteEventStore(self.connection)
        unresolved = self.store.get_unresolved_operation_by_physical_resource_lock(
            operation.physical_resource_lock_id
        )
        self.assertEqual(unresolved, operation)

    def test_terminalization_releases_the_partial_resource_lock(self) -> None:
        _, _, operation, intent_fact = self._record_approved_intent(70)
        persisted, _ = self._terminalize(
            operation,
            intent_fact,
            recorded_at=TWO_MINUTES_LATER,
        )

        self.assertEqual(persisted.state.value, "terminal_recorded")
        self.assertIsNone(
            self.store.get_unresolved_operation_by_physical_resource_lock(
                operation.physical_resource_lock_id
            )
        )


if __name__ == "__main__":
    unittest.main()
