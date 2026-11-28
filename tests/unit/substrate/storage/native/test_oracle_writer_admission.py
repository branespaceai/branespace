"""Concurrent visits take turns at the native Oracle writer, including on rollback."""

from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from threading import Event
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, Mock, patch

from branespace.data_layer.oracle.database.locks import OracleWriterAdmission
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionRollbackOutcomeUnknownError,
)


class OracleWriterAdmissionTests(TestCase):
    def test_local_writers_keep_arrival_order_and_release_on_body_failure(self):
        queue = OracleWriterAdmission(service_seconds=5)
        entered, order = Event(), []
        waiting = queue._condition.wait

        def observe_wait(timeout=None):
            entered.set()
            return waiting(timeout)

        def visit(index):
            with queue.turn(wait=True):
                order.append(index)
                if index == 1:
                    raise ValueError("writer rolled back")

        with ThreadPoolExecutor(2) as workers:
            with queue.turn(wait=True), patch.object(queue._condition, "wait", observe_wait):
                first = workers.submit(visit, 1)
                self.assertTrue(entered.wait(2))
                entered.clear()
                second = workers.submit(visit, 2)
                self.assertTrue(entered.wait(2))
                with self.assertRaises(TransactionAdmissionBusy), queue.turn(wait=False):
                    self.fail("A nonblocking writer competed for native admission")
            with self.assertRaises(ValueError):
                first.result(2)
            second.result(2)
        self.assertEqual(order, [1, 2])
        with queue.turn(wait=False):
            self.assertEqual(len(queue._tickets), 1)

    def test_expired_writer_never_enters_and_removes_only_its_ticket(self):
        queue = OracleWriterAdmission(service_seconds=0.01)
        with queue.turn(wait=True), ThreadPoolExecutor(1) as workers:

            def contended_visit():
                with queue.turn(wait=True):
                    self.fail("Expired writer entered its body")

            with self.assertRaises(TransactionAdmissionBusy):
                workers.submit(contended_visit).result(2)
            self.assertEqual(len(queue._tickets), 1)


@skipUnless(find_spec("oracledb"), "Oracle driver is optional")
class OracleCompatibilityWriterFailureTests(TestCase):
    def native_error(self, code, full_code):
        from oracledb import DatabaseError

        return DatabaseError(SimpleNamespace(code=code, full_code=full_code))

    def writer(self, *, failing_statement=None, failure=None, row_status=0):
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        connection = SimpleNamespace(
            autocommit=False,
            transaction_in_progress=False,
            cursor=lambda: cursor,
            commit=Mock(),
            rollback=Mock(),
        )
        visits = []

        def variable(kind, *args, **kwargs):
            # Model the native OUT values without changing the provider's admission helpers.
            value = Mock()
            value.getvalue.return_value = "CORE" if kind is str else 0
            return value

        def execute(statement, *args, **bindings):
            if statement.startswith("SET TRANSACTION"):
                stage = "begin"
                connection.transaction_in_progress = True
            elif "FOR UPDATE" in statement:
                stage = "row"
                if row_status:
                    bindings["status"].getvalue.return_value = row_status
            elif "DBMS_LOCK.REQUEST" in statement:
                stage = "maintenance"
            else:
                self.fail(f"Unexpected native statement: {statement}")
            visits.append(stage)
            if stage == failing_statement:
                raise failure

        cursor.execute.side_effect = execute
        cursor.var.side_effect = variable
        connection.rollback.side_effect = lambda: setattr(
            connection, "transaction_in_progress", False
        )
        transactions = OracleUnitOfWork(connection)
        self.enterContext(patch.object(transactions, "_native_witness", return_value=("tx", 1)))
        return transactions, connection, visits

    def test_later_lock_error_and_driver_timeout_are_not_unstarted_row_refusals(self):
        for stage, code, full_code, expected in (
            ("begin", 54, "ORA-00054", ["begin"]),
            ("maintenance", 30006, "ORA-30006", ["begin", "row", "maintenance"]),
            ("row", 30006, "ORA-30006", ["begin", "row"]),
            ("row", 0, "DPY-4024", ["begin", "row"]),
        ):
            for defer in (True, False):
                with self.subTest(stage=stage, full_code=full_code, defer=defer):
                    error = self.native_error(code, full_code)
                    manager, connection, visits = self.writer(
                        failing_statement=stage, failure=error
                    )
                    with (
                        self.assertRaises(type(error)) as caught,
                        manager.transaction(defer_unstarted=defer),
                    ):
                        self.fail("The failed writer entered its body")
                    self.assertIs(caught.exception, error)
                    self.assertIsNone(manager._unstarted_refusal)
                    self.assertEqual(visits, expected)
                    connection.rollback.assert_called_once_with()
                    connection.commit.assert_not_called()

    def test_lock_error_in_transaction_body_rolls_back_without_replaying(self):
        for defer in (True, False):
            with self.subTest(defer=defer):
                error = self.native_error(30006, "ORA-30006")
                manager, connection, visits = self.writer()
                with (
                    self.assertRaises(type(error)) as caught,
                    manager.transaction(defer_unstarted=defer) as scope,
                ):
                    visits.append("body")
                    raise error
                self.assertIs(caught.exception, error)
                manager.require_rolled_back(scope)
                self.assertIsNone(manager._unstarted_refusal)
                self.assertEqual(visits, ["begin", "row", "maintenance", "body"])
                connection.rollback.assert_called_once_with()
                connection.commit.assert_not_called()

    def test_unconfirmed_rollback_takes_precedence_over_native_row_refusal(self):
        for defer in (True, False):
            with self.subTest(defer=defer):
                manager, connection, visits = self.writer(row_status=-3)
                connection.rollback.side_effect = OSError("rollback acknowledgement unavailable")
                with (
                    self.assertRaises(TransactionRollbackOutcomeUnknownError),
                    manager.transaction(defer_unstarted=defer),
                ):
                    self.fail("The refused writer entered its body")
                self.assertIsNone(manager._unstarted_refusal)
                self.assertEqual(visits, ["begin", "row"])
                connection.rollback.assert_called_once_with()
                connection.commit.assert_not_called()
