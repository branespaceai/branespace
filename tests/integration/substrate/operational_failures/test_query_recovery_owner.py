"""In-memory receipt custody, bounded draining and worker shutdown."""

import unittest
from threading import Event, Thread
from unittest.mock import Mock

from branespace.app.services.relevance.query.settlement_recovery import QuerySettlementRecovery


class QuerySettlementRecoveryTests(unittest.TestCase):
    """Only retained receipt callbacks run; admission never evicts unresolved work."""

    def recovery(self, **options):
        recovery = QuerySettlementRecovery(**options)
        self.addCleanup(recovery.stop)
        return recovery

    def test_capacity_is_reserved_before_work_and_released_after_creation_failure(self):
        recovery = self.recovery(capacity=1)
        effect = Mock()
        with recovery.reserve("first"):
            pass
        with self.assertRaises(RuntimeError), recovery.reserve("second"):
            effect()
        effect.assert_not_called()
        recovery.settled("first")
        with (
            self.assertRaisesRegex(ValueError, "creation failed"),
            recovery.reserve("failed-create"),
        ):
            raise ValueError("creation failed")
        with recovery.reserve("replacement"):
            effect()
        effect.assert_called_once()

    def test_first_retained_outcome_wins_over_late_success(self):
        recovery = self.recovery()
        unknown = Mock(return_value=True)
        late_success = Mock(return_value=True)
        with recovery.reserve("operation"):
            pass
        with recovery.claim("operation") as acquired:
            self.assertTrue(acquired)
            recovery.recover("operation", unknown)
            recovery.recover("operation", late_success)
        with recovery.claim("operation") as acquired:
            self.assertFalse(acquired)
        self.assertEqual(recovery.pending, 1)
        recovery.retry_pending()
        unknown.assert_called_once()
        late_success.assert_not_called()
        self.assertEqual(recovery.pending, 0)

    def test_concurrent_drains_cannot_run_same_receipt_twice(self):
        recovery = self.recovery()
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        calls = []

        def receipt():
            calls.append("receipt")
            entered.set()
            if not release.wait(3):
                raise TimeoutError("fixture release missing")
            return True

        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        worker = Thread(target=recovery.retry_pending)
        worker.start()
        self.addCleanup(worker.join, 3)
        try:
            self.assertTrue(entered.wait(3))
            recovery.retry_pending()
            self.assertEqual(calls, ["receipt"])
            self.assertEqual(recovery.pending, 1)
        finally:
            release.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(recovery.pending, 0)

    def test_failed_retry_keeps_exact_callback_until_proven_success(self):
        recovery = self.recovery(max_batch=2)
        receipt = Mock(side_effect=[RuntimeError("temporary"), False, 1, True])
        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        for expected_calls in range(1, 4):
            recovery.retry_pending()
            self.assertEqual(receipt.call_count, expected_calls)
            self.assertEqual(recovery.pending, 1)
        recovery.retry_pending()
        self.assertEqual(receipt.call_count, 4)
        self.assertEqual(recovery.pending, 0)

    def test_drain_is_bounded_and_stops_after_persistence_failure(self):
        recovery = self.recovery(max_batch=2)
        callbacks = [Mock(return_value=True) for _ in range(4)]
        callbacks[1].return_value = False
        for index, callback in enumerate(callbacks):
            with recovery.reserve(str(index)):
                pass
            recovery.recover(str(index), callback)
        recovery.retry_pending()
        self.assertEqual([callback.call_count for callback in callbacks], [1, 1, 0, 0])
        self.assertEqual(recovery.pending, 3)
        callbacks[1].return_value = True
        recovery.retry_pending()
        self.assertEqual(sum(callback.call_count for callback in callbacks), 4)
        self.assertEqual(recovery.pending, 1)
        recovery.retry_pending()
        self.assertEqual(recovery.pending, 0)

    def test_owner_worker_retries_receipt_and_stop_prevents_restart_or_replay(self):
        recovery = self.recovery(poll_interval_seconds=0.01)
        completed = Event()
        attempts = []

        def receipt():
            attempts.append("receipt")
            if len(attempts) == 1:
                return False
            completed.set()
            return True

        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        recovery.start()
        recovery.start()
        self.assertTrue(completed.wait(3))
        recovery.stop()
        self.assertEqual(attempts, ["receipt", "receipt"])
        self.assertEqual(recovery.pending, 0)
        recovery.retry_pending()
        self.assertEqual(attempts, ["receipt", "receipt"])
        with self.assertRaises(RuntimeError):
            recovery.start()
        with self.assertRaises(RuntimeError), recovery.reserve("after-stop"):
            self.fail("stopped owner admitted work")

    def test_stopping_an_unstarted_owner_keeps_pending_evidence_without_running_it(self):
        recovery = self.recovery()
        receipt = Mock(return_value=True)
        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        recovery.stop()
        recovery.retry_pending()
        receipt.assert_not_called()
        self.assertEqual(recovery.pending, 1)
        with recovery.claim("operation") as acquired:
            self.assertFalse(acquired)

    def test_stop_timeout_is_explicit_and_later_join_cleans_up_owned_worker(self):
        recovery = self.recovery(poll_interval_seconds=0.01)
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def receipt():
            entered.set()
            if not release.wait(3):
                raise TimeoutError("fixture release missing")
            return True

        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        recovery.start()
        try:
            self.assertTrue(entered.wait(3))
            with self.assertRaisesRegex(RuntimeError, "did not stop"):
                recovery.stop(timeout_seconds=0)
            with self.assertRaises(RuntimeError), recovery.reserve("new"):
                self.fail("stopping worker admitted new operation")
        finally:
            release.set()
            recovery.stop()
        self.assertEqual(recovery.pending, 0)

    def test_already_reserved_completion_keeps_custody_after_owner_stop(self):
        recovery = self.recovery()
        with recovery.reserve("operation"):
            pass
        recovery.stop()
        receipt = Mock(return_value=True)
        with recovery.claim("operation") as acquired:
            self.assertTrue(acquired)
            recovery.recover("operation", receipt)
        recovery.retry_pending()
        self.assertEqual(recovery.pending, 1)
        receipt.assert_not_called()

    def test_failed_receipt_cannot_starve_an_unrelated_retained_receipt(self):
        recovery = self.recovery(max_batch=1)
        failed = Mock(return_value=False)
        successful = Mock(return_value=True)
        for identity, receipt in (("failed", failed), ("successful", successful)):
            with recovery.reserve(identity):
                pass
            recovery.recover(identity, receipt)
        recovery.retry_pending()
        self.assertEqual(recovery.pending, 2)
        successful.assert_not_called()
        recovery.retry_pending()
        successful.assert_called_once()
        self.assertEqual(recovery.pending, 1)
        failed.assert_called_once()

    def test_stop_waits_for_manual_drain_without_claiming_it_has_stopped(self):
        recovery = self.recovery()
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def receipt():
            entered.set()
            if not release.wait(3):
                raise TimeoutError("fixture release missing")
            return True

        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        thread = Thread(target=recovery.retry_pending)
        thread.start()
        self.addCleanup(thread.join, 3)
        try:
            self.assertTrue(entered.wait(3))
            with self.assertRaisesRegex(RuntimeError, "did not stop"):
                recovery.stop(timeout_seconds=0)
        finally:
            release.set()
            thread.join(3)
            recovery.stop()
        self.assertFalse(thread.is_alive())
        self.assertEqual(recovery.pending, 0)
