from __future__ import annotations

import threading
import time
import unittest
from types import SimpleNamespace

from branespace.app.services.relevance.maintenance.worker import (
    RelevanceHostProjectionMaintenanceWorker,
    RelevanceMaintenanceWorkerUnavailable,
)


class RelevanceHostProjectionMaintenanceWorkerTests(unittest.TestCase):
    def test_unknown_build_does_not_restart_provider_planning_during_reconciliation(self):
        from unittest.mock import Mock

        from branespace.app.services.relevance.maintenance.contracts import (
            RelevanceHostProjectionMaintenanceUnavailable,
        )
        from branespace.app.services.relevance.maintenance.planning import (
            RelevanceHostProjectionPlanner,
        )
        from branespace.kernel.domain.relevance.host_projection_jobs import (
            RelevanceHostProjectionLifecycleState,
        )

        planner = object.__new__(RelevanceHostProjectionPlanner)
        planner._prepare_route_identity_in_snapshot = Mock(
            return_value=(
                None,
                None,
                SimpleNamespace(source_authority_id="authority", source_corpus_id="corpus"),
            )
        )
        planner._authorization_inputs = Mock(
            side_effect=AssertionError("Uncertain build was replanned")
        )
        storage = Mock()
        storage.projections.get_build_for_source.return_value = SimpleNamespace(
            lifecycle_state=RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN,
            job_id="fixture.frozen",
        )
        with self.assertRaisesRegex(
            RelevanceHostProjectionMaintenanceUnavailable, "exact recovery"
        ):
            planner.prepare_reconciliation_inputs(
                source=SimpleNamespace(source_plugin_id="fixture.source"),
                records=(),
                active_scopes=(),
                storage=storage,
            )
        planner._authorization_inputs.assert_not_called()

    def test_shared_work_subscription_replaces_raw_commit_wakes_and_retries_only_on_reconciliation(
        self,
    ):
        from branespace.data_layer.common.transactions.connections import LocalStorageChanges

        changes, callbacks = LocalStorageChanges(), []
        worker = RelevanceHostProjectionMaintenanceWorker(
            reconcile=lambda: None, run_once=lambda: False, local_changes=changes
        )
        worker.bind_work_observations(
            lambda callback: (callbacks.append(callback), lambda: callbacks.clear())[1]
        )
        changes.settle(changes.begin(), outcome="committed")
        self.assertFalse(worker._wake.is_set())
        callbacks[0](True)
        self.assertTrue(worker._wake.is_set())
        worker._wake.clear()
        worker._retry_on_reconciliation = True
        callbacks[0](False)
        self.assertFalse(worker._wake.is_set())
        callbacks[0](False, reconcile=True)
        self.assertTrue(worker._wake.is_set())
        worker.stop()
        self.assertFalse(callbacks)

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

    def test_update_pause_settles_admitted_work_and_resumes_without_restart(self):
        for phase in ("reconcile", "run_once"):
            with self.subTest(phase=phase):
                self._assert_update_pause_settles(phase)

    def _assert_update_pause_settles(self, phase):
        entered, release, resumed = threading.Event(), threading.Event(), threading.Event()
        calls = []

        def callback(name):
            calls.append(name)
            if name == phase and not entered.is_set():
                entered.set()
                if not release.wait(2):
                    raise AssertionError("admitted callback was not released")
            elif name == phase:
                resumed.set()

        worker = RelevanceHostProjectionMaintenanceWorker(
            reconcile=lambda: callback("reconcile"),
            run_once=lambda: callback("run_once") or False,
            poll_interval_seconds=1,
        )
        try:
            worker.start()
            self.assertTrue(entered.wait(1))
            hold = worker.pause_for_update()
            self.assertFalse(worker.update_pause_settled(hold))
            worker.wake()
            self.assertFalse(resumed.wait(0.02))
            release.set()
            self._wait_for(lambda: worker.update_pause_settled(hold))
            before = list(calls)
            for _ in range(3):
                worker.wake()
            time.sleep(0.03)
            self.assertEqual(calls, before)
            self.assertTrue(worker.snapshot.running)
            worker.resume_after_update(hold)
            self.assertTrue(resumed.wait(1))
            self.assertEqual(worker.snapshot.failures_observed, 0)
        finally:
            release.set()
            worker.stop(timeout_seconds=1)

    def test_update_pause_is_owned_and_stale_handles_cannot_resume_a_later_pause(self):
        first = RelevanceHostProjectionMaintenanceWorker(
            reconcile=lambda: None, run_once=lambda: False
        )
        second = RelevanceHostProjectionMaintenanceWorker(
            reconcile=lambda: None, run_once=lambda: False
        )
        hold = first.pause_for_update()
        other = second.pause_for_update()
        self.assertTrue(first.update_pause_settled(hold))
        for invalid in (None, object(), other):
            with self.subTest(invalid=type(invalid).__name__):
                with self.assertRaises(RelevanceMaintenanceWorkerUnavailable):
                    first.resume_after_update(invalid)
                with self.assertRaises(RelevanceMaintenanceWorkerUnavailable):
                    first.update_pause_settled(invalid)
        with self.assertRaises(RelevanceMaintenanceWorkerUnavailable):
            first.pause_for_update()
        first.resume_after_update(hold)
        later = first.pause_for_update()
        with self.assertRaises(RelevanceMaintenanceWorkerUnavailable):
            first.resume_after_update(hold)
        self.assertTrue(first.update_pause_settled(later))
        first.resume_after_update(later)
        second.resume_after_update(other)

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
