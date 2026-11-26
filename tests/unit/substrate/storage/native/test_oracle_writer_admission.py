"""Concurrent visits take turns at the native Oracle writer, including on rollback."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from branespace.data_layer.oracle.database.locks import OracleWriterAdmission
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy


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
