"""SQL Server fixed confirmation never admits an executable generic participant."""

import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.data_layer.sqlserver.extensions.preparation_changes import (
    SQLServerProfilePreparationChangeReader,
)
from branespace.data_layer.sqlserver.transactions import fixed_reads as refresh_reads
from branespace.data_layer.sqlserver.transactions import unit_of_work
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from tests.unit.substrate.storage.authorization import test_closed_reads as oracle


class SQLServerClosedConfirmationTests(oracle.OracleClosedConfirmationTests):
    @staticmethod
    def reader_type(*args, **kwargs):
        return SQLServerProfilePreparationChangeReader(*args, connections=Mock(), **kwargs)

    dialect = "sqlserver"

    def test_logical_close_during_observation_withholds_result_and_releases_borrow(self):
        owner = SQLServerProfilePreparationChangeReader(
            None,
            self.identity.store_id,
            connections=SimpleNamespace(borrow=lambda *_args, **_: nullcontext(object())),
        )
        with self.assertRaises(ValueError), owner._open():
            owner.close()
        self.assertIsNone(owner._connection)

    def test_replaced_observation_connection_cannot_release_facts(self):
        owner = SQLServerProfilePreparationChangeReader(
            None,
            self.identity.store_id,
            connections=SimpleNamespace(borrow=lambda *_args, **_: nullcontext(object())),
        )
        with self.assertRaises(ValueError), owner._open():
            owner._connection = object()
        self.assertIsNone(owner._connection)


class SQLServerClosedReadLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.connection = SimpleNamespace(autocommit=True)
        self.manager = unit_of_work.SQLServerUnitOfWork(self.connection, readonly=True)
        self.manager._native_read_state = Mock(side_effect=AssertionError("generic witness read"))
        self.enterContext(
            patch.object(
                unit_of_work,
                "in_transaction",
                side_effect=AssertionError("separate native idle read"),
            )
        )
        self.control = self.enterContext(patch.object(refresh_reads, "_control"))

    def test_fixed_read_releases_only_after_acknowledged_native_cleanup(self):
        with refresh_reads._snapshot(self.manager):
            self.assertTrue(self.manager._reading)
        self.assertEqual(
            self.control.call_args_list,
            [
                unittest.mock.call(self.connection, refresh_reads._BEGIN),
                unittest.mock.call(self.connection, refresh_reads._END),
            ],
        )
        self.assertFalse(self.manager._reading)
        self.assertIsNone(self.manager._read_thread)
        self.assertIsNone(self.manager._read_token)
        self.manager._native_read_state.assert_not_called()

    def test_unacknowledged_begin_never_rolls_back_unproven_transaction_custody(self):
        self.control.side_effect = RuntimeError("synthetic lost begin reply")
        with self.assertRaises(TransactionScopeError), refresh_reads._snapshot(self.manager):
            self.fail("Unconfirmed begin admitted the read")
        self.assertTrue(self.manager._uncertain)
        self.assertTrue(self.manager._read_retired)
        self.control.assert_called_once_with(self.connection, refresh_reads._BEGIN)
        with self.assertRaises(TransactionScopeError), refresh_reads._snapshot(self.manager):
            self.fail("Unconfirmed begin owner was reused")
        self.assertEqual(self.control.call_count, 1)

    def test_interrupted_begin_retains_cancellation_without_issuing_rollback(self):
        self.control.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt), refresh_reads._snapshot(self.manager):
            self.fail("Interrupted begin admitted the read")
        self.assertTrue(self.manager._uncertain)
        self.assertTrue(self.manager._read_retired)
        self.assertFalse(self.manager._reading)
        self.assertIsNone(self.manager._read_thread)
        self.control.assert_called_once_with(self.connection, refresh_reads._BEGIN)

    def test_outer_exception_handler_does_not_weaken_successful_snapshot_cleanup(self):
        try:
            raise ValueError("Caller is handling an unrelated failure")
        except ValueError:
            with refresh_reads._snapshot(self.manager):
                pass
        self.control.assert_called_with(self.connection, refresh_reads._END)

    def test_cleanup_failure_is_unknown_and_is_not_retried(self):
        self.control.side_effect = [None, RuntimeError("synthetic lost rollback reply")]
        with self.assertRaises(TransactionRollbackOutcomeUnknownError):
            with refresh_reads._snapshot(self.manager):
                pass
            self.fail("Read result escaped unconfirmed cleanup")
        self.assertTrue(self.manager._uncertain)
        self.assertTrue(self.manager._read_retired)
        self.assertFalse(self.manager._reading)
        self.assertEqual(self.control.call_count, 2)
        with self.assertRaises(TransactionScopeError), refresh_reads._snapshot(self.manager):
            self.fail("Retired read owner was reused")
        self.assertEqual(self.control.call_count, 2)

    def test_changed_owner_is_rejected_and_original_connection_is_cleaned(self):
        replacement = SimpleNamespace(autocommit=True)
        with self.assertRaises(TransactionScopeError), refresh_reads._snapshot(self.manager):
            self.manager._connection = replacement
        self.assertTrue(self.manager._read_retired)
        self.control.assert_called_with(self.connection, refresh_reads._ABORT)

    def test_foreign_writer_or_nested_owner_never_starts_a_fixed_read(self):
        for change in (
            "writer",
            "scope",
            "phase",
            "thread",
            "token",
            "retired",
            "uncertain",
            "reading",
        ):
            with self.subTest(change=change):
                owner = unit_of_work.SQLServerUnitOfWork(self.connection, readonly=True)
                setattr(
                    owner,
                    {
                        "writer": "_readonly",
                        "scope": "_scope",
                        "phase": "_storage_phase",
                        "thread": "_read_thread",
                        "token": "_read_token",
                        "retired": "_read_retired",
                        "uncertain": "_uncertain",
                        "reading": "_reading",
                    }[change],
                    False if change == "writer" else object(),
                )
                with (
                    self.assertRaises((TransactionScopeError, unit_of_work.TransactionError)),
                    refresh_reads._snapshot(owner),
                ):
                    self.fail("Ineligible owner entered fixed read")
        self.control.assert_not_called()


class SQLServerFixedControlTests(unittest.TestCase):
    def test_every_native_result_is_consumed_before_control_is_acknowledged(self):
        cursor = Mock(description=None)
        cursor.nextset.side_effect = [True, True, False]
        connection = SimpleNamespace(cursor=Mock(return_value=cursor))
        refresh_reads._control(connection, refresh_reads._BEGIN)
        self.assertEqual(cursor.nextset.call_count, 3)
        cursor.close.assert_called_once()

    def test_late_native_error_or_unexpected_rows_are_not_discarded(self):
        for kind in ("error", "rows"):
            with self.subTest(kind=kind):
                cursor = Mock(description=None)

                def later(kind=kind, cursor=cursor):
                    if kind == "error":
                        raise RuntimeError("synthetic late batch error")
                    cursor.description = ("unexpected",)
                    return True

                cursor.nextset.side_effect = later
                connection = SimpleNamespace(cursor=Mock(return_value=cursor))
                with self.assertRaises((RuntimeError, TransactionScopeError)):
                    refresh_reads._control(connection, refresh_reads._END)
                cursor.close.assert_called_once()
