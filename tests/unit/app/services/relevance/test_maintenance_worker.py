from __future__ import annotations

import threading
import time
import unittest

from branespace.app.services.relevance.maintenance_worker import (
    RelevanceHostProjectionMaintenanceWorker,
)


class RelevanceHostProjectionMaintenanceWorkerTests(unittest.TestCase):
    def test_startup_reconciles_and_drains_only_the_bounded_attempts(self) -> None:
        reconciled = threading.Event()
        drained = threading.Event()
        lock = threading.Lock()
        calls = 0

        def reconcile() -> None:
            reconciled.set()

        def run_once() -> bool:
            nonlocal calls
            with lock:
                calls += 1
                if calls == 3:
                    drained.set()
            return True

        worker = RelevanceHostProjectionMaintenanceWorker(
            reconcile=reconcile,
            run_once=run_once,
            poll_interval_seconds=1,
            max_attempts_per_cycle=3,
        )
        try:
            worker.start()
            self.assertTrue(reconciled.wait(1))
            self.assertTrue(drained.wait(1))
            time.sleep(0.02)
            self.assertEqual(calls, 3)
        finally:
            worker.stop(timeout_seconds=1)

        snapshot = worker.snapshot
        self.assertFalse(snapshot.running)
        self.assertEqual(snapshot.cycles_completed, 1)
        self.assertEqual(snapshot.attempts_completed, 3)

    def test_wake_is_nonblocking_and_runs_reconciliation_again(self) -> None:
        second_cycle = threading.Event()
        lock = threading.Lock()
        reconciliations = 0

        def reconcile() -> None:
            nonlocal reconciliations
            with lock:
                reconciliations += 1
                if reconciliations == 2:
                    second_cycle.set()

        worker = RelevanceHostProjectionMaintenanceWorker(
            reconcile=reconcile,
            run_once=lambda: False,
            poll_interval_seconds=1,
        )
        try:
            worker.start()
            self._wait_for(lambda: worker.snapshot.cycles_completed >= 1)
            started = time.monotonic()
            worker.wake()
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 0.05)
            self.assertTrue(second_cycle.wait(1))
        finally:
            worker.stop(timeout_seconds=1)

    def test_callback_failure_is_observed_and_next_wake_recovers(self) -> None:
        recovered = threading.Event()
        calls = 0

        def reconcile() -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("injected restart-safe failure")
            recovered.set()

        worker = RelevanceHostProjectionMaintenanceWorker(
            reconcile=reconcile,
            run_once=lambda: False,
            poll_interval_seconds=1,
        )
        try:
            worker.start()
            self._wait_for(lambda: worker.snapshot.failures_observed == 1)
            worker.wake()
            self.assertTrue(recovered.wait(1))
        finally:
            worker.stop(timeout_seconds=1)

        self.assertGreaterEqual(worker.snapshot.cycles_completed, 2)
        self.assertEqual(worker.snapshot.failures_observed, 1)

    @staticmethod
    def _wait_for(predicate: object) -> None:
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            if callable(predicate) and predicate():
                return
            time.sleep(0.005)
        raise AssertionError("condition was not reached before the test deadline")


if __name__ == "__main__":
    unittest.main()
