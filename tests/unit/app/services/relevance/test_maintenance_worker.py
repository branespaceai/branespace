from __future__ import annotations

import threading
import time
import unittest
from types import SimpleNamespace

from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceState,
)
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionMaintenanceService,
)
from branespace.app.services.relevance.maintenance.worker import (
    RelevanceHostProjectionMaintenanceWorker,
)


class RelevanceHostProjectionMaintenanceWorkerTests(unittest.TestCase):
    def test_progress_drains_in_bounded_cycles_without_an_idle_poll_delay(self) -> None:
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
                if calls == 7:
                    drained.set()
            return calls < 7

        worker = RelevanceHostProjectionMaintenanceWorker(
            reconcile=reconcile,
            run_once=run_once,
            poll_interval_seconds=1,
            max_attempts_per_cycle=3,
        )
        try:
            worker.start()
            self.assertTrue(reconciled.wait(1))
            self.assertTrue(drained.wait(0.5), "progress waited for the one-second idle poll")
            self._wait_for(lambda: worker.snapshot.cycles_completed == 3)
            self.assertEqual(calls, 7)
        finally:
            worker.stop(timeout_seconds=1)

        snapshot = worker.snapshot
        self.assertFalse(snapshot.running)
        self.assertEqual(snapshot.cycles_completed, 3)
        self.assertEqual(snapshot.attempts_completed, 7)

    def test_retry_unknown_and_idle_do_not_trigger_immediate_continuation(self) -> None:
        for state in (
            RelevanceHostProjectionMaintenanceState.RETRY,
            RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN,
            RelevanceHostProjectionMaintenanceState.IDLE,
        ):
            with self.subTest(state=state):
                owner = SimpleNamespace(
                    run_once=lambda state=state: SimpleNamespace(more_work=True, state=state)
                )
                self.assertFalse(
                    RelevanceHostProjectionMaintenanceService.run_once_more_work(owner)
                )

    def test_no_progress_waits_and_stop_interrupts_the_wait(self) -> None:
        calls = []
        worker = RelevanceHostProjectionMaintenanceWorker(
            reconcile=lambda: None,
            run_once=lambda: calls.append(1) or False,
            poll_interval_seconds=1,
        )
        try:
            worker.start()
            self._wait_for(lambda: worker.snapshot.cycles_completed == 1)
            time.sleep(0.04)
            self.assertEqual(calls, [1])
            started = time.monotonic()
            worker.stop(timeout_seconds=0.5)
            self.assertLess(time.monotonic() - started, 0.5)
        finally:
            worker.stop(timeout_seconds=1)

    def test_stop_interrupts_a_progressing_backlog(self) -> None:
        worker = RelevanceHostProjectionMaintenanceWorker(
            reconcile=lambda: None,
            run_once=lambda: True,
            poll_interval_seconds=1,
            max_attempts_per_cycle=3,
        )
        try:
            worker.start()
            self._wait_for(lambda: worker.snapshot.cycles_completed >= 2)
            worker.stop(timeout_seconds=0.5)
            snapshot = worker.snapshot
            self.assertFalse(snapshot.running)
            time.sleep(0.02)
            self.assertEqual(worker.snapshot, snapshot)
        finally:
            worker.stop(timeout_seconds=1)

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
