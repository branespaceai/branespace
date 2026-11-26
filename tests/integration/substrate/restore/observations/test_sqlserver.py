"""Verify SQL Server retains the intended native read snapshot."""

import unittest
from unittest.mock import patch

from tests.support.substrate.sqlserver import (
    SQLSERVER_AVAILABLE,
    SQLSERVER_REQUIRED,
    initialize_fixture,
)


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerReadSnapshotGuardTests(unittest.TestCase):
    """Native transaction identity is required independently of a DML count."""

    def setUp(self):
        # These transaction tests intentionally provision only their own tiny
        # tables, not the complete Core namespace. Keep native session checks.
        self.native = initialize_fixture(self, initialize=False)

    def assert_retired(self, uow):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.assertRaises(TransactionScopeError), uow.read_snapshot():
            self.fail("A retired participant entered another read snapshot")
        with self.assertRaises(TransactionScopeError), uow.transaction():
            self.fail("A retired participant entered a writer transaction")

    def test_owned_snapshot_keeps_native_identity_without_server_wide_privileges(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with uow.read_snapshot():
                before = uow._native_read_state()
                self.assertEqual(row(connection, "SELECT 7 AS value"), {"value": 7})
                uow.require_readable(connection)
                self.assertEqual(before, uow._native_read_state())
            with uow.read_snapshot():
                self.assertNotEqual(before[0], uow._native_read_state()[0])

    def test_replaced_transaction_cannot_reuse_an_unchanged_write_counter(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), uow.read_snapshot():
                before = uow._native_read_state()
                execute(connection, "COMMIT TRANSACTION")
                execute(connection, "BEGIN TRANSACTION")
                after = uow._native_read_state()
                self.assertNotEqual(before[0], after[0])
                self.assertEqual(before[1:], after[1:])
                with self.assertRaises(TransactionScopeError):
                    uow.require_readable(connection)
                self.assertTrue(uow._read_retired)
            self.assert_retired(uow)

    def test_replacement_is_rejected_at_exit_without_another_read(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), uow.read_snapshot():
                execute(connection, "COMMIT TRANSACTION")
                execute(connection, "BEGIN TRANSACTION")
            self.assert_retired(uow)

    def test_replaced_read_retires_even_when_body_raises(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaisesRegex(ValueError, "body failed"), uow.read_snapshot():
                execute(connection, "COMMIT TRANSACTION")
                execute(connection, "BEGIN TRANSACTION")
                raise ValueError("body failed")
            self.assert_retired(uow)

    def test_ordinary_read_exception_preserves_the_participant(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaisesRegex(ValueError, "body failed"), uow.read_snapshot():
                raise ValueError("body failed")
            with uow.read_snapshot():
                uow.require_readable(connection)

    def test_isolation_change_retires_the_read_participant(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), uow.read_snapshot():
                execute(connection, "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            self.assert_retired(uow)

    def test_rolled_back_triggered_dml_retires_the_read_participant(self):
        from branespace.data_layer.sqlserver.database.change_tracking import _definition
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.native.owner, namespace_required=False) as owner:
            execute(owner, "CREATE TABLE sqlserver_storage_changes(singleton int,revision bigint)")
            execute(owner, "INSERT INTO sqlserver_storage_changes VALUES(1,0)")
            execute(owner, "CREATE TABLE observed_writes(value int)")
            execute(owner, "INSERT INTO observed_writes VALUES(1)")
            execute(owner, _definition("observed_writes"))
            execute(owner, "GRANT SELECT,UPDATE ON observed_writes TO " + self.native.runtime.user)
        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), uow.read_snapshot():
                before = uow._native_read_state()
                execute(connection, "SAVE TRANSACTION adversarial_write")
                execute(connection, "UPDATE observed_writes SET value=2")
                execute(connection, "ROLLBACK TRANSACTION adversarial_write")
                self.assertEqual(row(connection, "SELECT value FROM observed_writes"), {"value": 1})
                after = uow._native_read_state()
                self.assertEqual(before[:-1], after[:-1])
                self.assertGreater(after[-1], before[-1])
            self.assert_retired(uow)

    def test_failed_native_evidence_permanently_retires_the_participant(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with (
                patch.object(uow, "_native_read_state", side_effect=RuntimeError("proof failed")),
                self.assertRaisesRegex(RuntimeError, "proof failed"),
                uow.read_snapshot(),
            ):
                self.fail("A read entered without native evidence")
            self.assert_retired(uow)

    def prepare_writer(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute

        with open_connection(self.native.owner, namespace_required=False) as owner:
            execute(owner, "CREATE TABLE core_write_serialization(singleton int)")
            execute(owner, "INSERT INTO core_write_serialization VALUES(1)")
            execute(owner, "CREATE TABLE writer_value(value int CHECK(value<10))")
            execute(owner, "INSERT INTO writer_value VALUES(1)")

    def test_writer_replacement_cannot_claim_rollback_of_the_original(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
            TransactionScopeError,
        )

        self.prepare_writer()
        with open_connection(self.native.owner, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                uow.transaction() as scope,
            ):
                execute(connection, "UPDATE writer_value SET value=2")
                execute(connection, "COMMIT TRANSACTION")
                execute(connection, "BEGIN TRANSACTION")
                with self.assertRaises(TransactionScopeError):
                    uow._callback_witness()
                raise ValueError("The callback failure was caught by its caller")
            self.assertEqual(scope.outcome, "unknown")
            self.assertEqual(row(connection, "SELECT value FROM writer_value"), {"value": 2})
            self.assert_retired(uow)

    def test_writer_replacement_is_unknown_at_commit_without_another_check(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        self.prepare_writer()
        with open_connection(self.native.owner, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with (
                patch.object(uow, "_validate_deferred_references"),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                uow.transaction() as scope,
            ):
                execute(connection, "COMMIT TRANSACTION")
                execute(connection, "BEGIN TRANSACTION")
            self.assertEqual(scope.outcome, "unknown")
            self.assert_retired(uow)

    def test_ordinary_writer_exception_still_proves_rollback(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        self.prepare_writer()
        with open_connection(self.native.owner, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaisesRegex(ValueError, "ordinary failure"), uow.transaction() as scope:
                execute(connection, "UPDATE writer_value SET value=2")
                raise ValueError("ordinary failure")
            self.assertEqual(scope.outcome, "rolled_back")
            self.assertEqual(row(connection, "SELECT value FROM writer_value"), {"value": 1})
            with uow.read_snapshot():
                uow.require_readable(connection)

    def test_server_ended_writer_cannot_be_certified_by_later_rollback(self):
        from pyodbc import DatabaseError

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        self.prepare_writer()
        with open_connection(self.native.owner, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                uow.transaction() as scope,
            ):
                execute(connection, "SET XACT_ABORT ON")
                with self.assertRaises(DatabaseError):
                    execute(connection, "UPDATE writer_value SET value=20")
                # Outside a server-side TRY/CATCH, this constraint failure ends
                # the native transaction before the next client command. An
                # empty transaction state cannot prove the original outcome.
                self.assertEqual(
                    row(connection, "SELECT XACT_STATE() AS state,@@TRANCOUNT AS nesting"),
                    {"state": 0, "nesting": 0},
                )
                raise ValueError("The server already ended this transaction")
            self.assertEqual(scope.outcome, "unknown")
            self.assertEqual(row(connection, "SELECT value FROM writer_value"), {"value": 1})
            self.assert_retired(uow)
