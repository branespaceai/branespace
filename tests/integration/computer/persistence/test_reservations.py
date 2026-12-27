from __future__ import annotations

import tempfile
import unittest
from unittest.mock import patch

from branespace.app.services.computer_executions.persistence import operations as persistence
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionOperationState,
)
from tests.support.computer.persistence.execution import (
    AUTHORITY_ID,
    CHALLENGE_ID,
    OPERATION_ID,
    _ApprovedExecutionMixin,
    _row_count,
)
from tests.support.substrate.home import initialized_home


class ComputerExecutionReservationPersistenceTests(_ApprovedExecutionMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.app_home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self._arrange_approval()

    def test_t1_reservation_identity_mismatch_rolls_back_entire_admission(self) -> None:
        with self._connection() as connection:
            events_before = SQLiteEventStore(connection).list_events()
        exact_read = SQLiteComputerExecutionStore.get_physical_resource_reservation
        mismatch_injected = False

        def mismatched_reservation(store, lock_id):
            nonlocal mismatch_injected
            reservation = exact_read(store, lock_id)
            if reservation is None:
                return None
            mismatch_injected = True
            return (*reservation[:3], "2026-07-22T12:00:59Z")

        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "get_physical_resource_reservation",
                new=mismatched_reservation,
            ),
            self.assertRaises(persistence.ComputerExecutionPersistenceUnavailableError),
        ):
            self._persist_t1(self.idempotency)

        self.assertTrue(mismatch_injected)

        with self._connection() as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            self.assertEqual(store.get_challenge(CHALLENGE_ID), self.approved)
            self.assertIsNone(store.get_authority(AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OPERATION_ID))
            self.assertEqual(SQLiteEventStore(connection).list_events(), events_before)
            self.assertEqual(_row_count(connection, "command_idempotency"), 0)
            self.assertEqual(
                _row_count(connection, "computer_execution_physical_resource_reservations"),
                0,
            )

    def test_t1_fresh_readback_rejects_lost_physical_reservation(self) -> None:
        receipt = self._persist_t1_receipt()
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM computer_execution_physical_resource_reservations "
                "WHERE physical_resource_lock_id = ?",
                (receipt.operation.physical_resource_lock_id,),
            )

        with self.assertRaises(
            persistence.ComputerExecutionPersistenceOutcomeUnknownError
        ) as captured:
            persistence.confirm_t1(
                storage_provider=self._fresh_provider(),
                app_home=self.app_home,
                receipt=receipt,
            )

        self._assert_quarantine_hint(captured.exception)

    def test_t2_rejects_corrupt_reservation_identity_and_rolls_back_terminal(self) -> None:
        t1 = self._persist_and_confirm_t1()
        with self._connection() as connection:
            connection.execute(
                "UPDATE computer_execution_physical_resource_reservations "
                "SET reserved_at = '2026-07-22T12:00:59Z' "
                "WHERE physical_resource_lock_id = ?",
                (t1.receipt.operation.physical_resource_lock_id,),
            )

        with self.assertRaises(
            persistence.ComputerExecutionPersistenceOutcomeUnknownError
        ) as captured:
            self._persist_t2(t1)

        self._assert_quarantine_hint(captured.exception)
        with self._connection() as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            operation = store.get_operation(OPERATION_ID)
            self.assertIsNotNone(operation)
            assert operation is not None
            self.assertIs(operation.state, ComputerExecutionOperationState.INTENT_RECORDED)
            reservation = store.get_physical_resource_reservation(
                operation.physical_resource_lock_id
            )
            self.assertIsNotNone(reservation)
            assert reservation is not None
            self.assertEqual(reservation[3], "2026-07-22T12:00:59Z")
            self.assertEqual(
                _row_count(
                    connection,
                    "events",
                    where="WHERE event_type = ?",
                    parameters=(COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,),
                ),
                0,
            )

    def test_t2_fresh_readback_rejects_reintroduced_physical_reservation(self) -> None:
        t1 = self._persist_and_confirm_t1()
        receipt = self._persist_t2(t1)
        operation = receipt.operation
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO computer_execution_physical_resource_reservations (
                    physical_resource_lock_id,
                    operation_schema_id,
                    operation_id,
                    reserved_at
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    operation.physical_resource_lock_id,
                    operation.schema_id,
                    operation.operation_id,
                    operation.created_at,
                ),
            )

        with self.assertRaises(
            persistence.ComputerExecutionPersistenceOutcomeUnknownError
        ) as captured:
            persistence.confirm_t2(
                storage_provider=self._fresh_provider(),
                app_home=self.app_home,
                receipt=receipt,
            )

        self._assert_quarantine_hint(captured.exception)

    def test_t2_fresh_readback_accepts_newer_foreign_reservation(self) -> None:
        t1 = self._persist_and_confirm_t1()
        receipt = self._persist_t2(t1)
        operation = receipt.operation
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO computer_execution_physical_resource_reservations (
                    physical_resource_lock_id,
                    operation_schema_id,
                    operation_id,
                    reserved_at
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    operation.physical_resource_lock_id,
                    "computer.execute.operation_record.run_delegated.v1",
                    "00000000-0000-4000-8000-000000000099",
                    "2026-07-22T12:01:01Z",
                ),
            )

        confirmation = persistence.confirm_t2(
            storage_provider=self._fresh_provider(),
            app_home=self.app_home,
            receipt=receipt,
        )

        self.assertEqual(confirmation.receipt, receipt)


if __name__ == "__main__":
    unittest.main()
