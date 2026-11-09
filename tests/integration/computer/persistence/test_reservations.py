from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.computer_executions.persistence import operations as persistence
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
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
    T1_AT,
    T2_AT,
    _approved_challenge,
    _http_idempotency,
    _response,
    _row_count,
)


class ComputerExecutionReservationPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.app_home = ensure_home(Path(self._tmpdir.name) / ".branespace")
        initialize_selected_core(self.app_home)
        (
            self.approved,
            self.limits,
            self.policy,
            self.binding,
        ) = _approved_challenge(self.app_home)
        self.idempotency = _http_idempotency(self.approved)

    def _persist_t1_receipt(self) -> persistence.ComputerExecutionT1WriteReceipt:
        result = persistence.persist_t1(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            approved_challenge=self.approved,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
            binding=self.binding,
            policy=self.policy,
            limits=self.limits,
            recorded_at=T1_AT,
            http_idempotency=self.idempotency,
        )
        self.assertIs(result.state, persistence.ComputerExecutionT1PersistenceState.WRITTEN)
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        return result.receipt

    def _persist_and_confirm_t1(
        self,
    ) -> persistence.ComputerExecutionT1Confirmation:
        return persistence.confirm_t1(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            receipt=self._persist_t1_receipt(),
        )

    def test_t1_reservation_identity_mismatch_rolls_back_entire_admission(self) -> None:
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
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
            persistence.persist_t1(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                approved_challenge=self.approved,
                authority_id=AUTHORITY_ID,
                operation_id=OPERATION_ID,
                binding=self.binding,
                policy=self.policy,
                limits=self.limits,
                recorded_at=T1_AT,
                http_idempotency=self.idempotency,
            )

        self.assertTrue(mismatch_injected)

        with closing(connect_existing_database(database_path(self.app_home))) as connection:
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
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            connection.execute(
                "DELETE FROM computer_execution_physical_resource_reservations "
                "WHERE physical_resource_lock_id = ?",
                (receipt.operation.physical_resource_lock_id,),
            )

        with self.assertRaises(
            persistence.ComputerExecutionPersistenceOutcomeUnknownError
        ) as captured:
            persistence.confirm_t1(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                receipt=receipt,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )

    def test_t2_rejects_corrupt_reservation_identity_and_rolls_back_terminal(self) -> None:
        t1 = self._persist_and_confirm_t1()
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            connection.execute(
                "UPDATE computer_execution_physical_resource_reservations "
                "SET reserved_at = '2026-07-22T12:00:59Z' "
                "WHERE physical_resource_lock_id = ?",
                (t1.receipt.operation.physical_resource_lock_id,),
            )

        with self.assertRaises(
            persistence.ComputerExecutionPersistenceOutcomeUnknownError
        ) as captured:
            persistence.persist_t2(
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                t1=t1,
                response=_response(),
                recorded_at=T2_AT,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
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
        receipt = persistence.persist_t2(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            t1=t1,
            response=_response(),
            recorded_at=T2_AT,
        )
        operation = receipt.operation
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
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
                storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
                app_home=self.app_home,
                receipt=receipt,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )

    def test_t2_fresh_readback_accepts_newer_foreign_reservation(self) -> None:
        t1 = self._persist_and_confirm_t1()
        receipt = persistence.persist_t2(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            t1=t1,
            response=_response(),
            recorded_at=T2_AT,
        )
        operation = receipt.operation
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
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
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            receipt=receipt,
        )

        self.assertEqual(confirmation.receipt, receipt)


if __name__ == "__main__":
    unittest.main()
