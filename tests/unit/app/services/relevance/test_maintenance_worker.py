from __future__ import annotations

import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceState,
)
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionMaintenanceService,
)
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

    def test_shutdown_drains_only_the_admitted_callback(self) -> None:
        for phase in ("reconcile", "run_once"):
            with self.subTest(phase=phase):
                self._assert_shutdown_drains_callback(phase)

    def _assert_shutdown_drains_callback(self, phase: str) -> None:
        with ThreadPoolExecutor(max_workers=1) as executor:
            entered = threading.Event()
            release = threading.Event()
            calls: list[str] = []

            def callback(name: str) -> None:
                calls.append(name)
                if name == phase:
                    entered.set()
                    if not release.wait(2):
                        raise AssertionError("test did not release the admitted callback")

            def run_once() -> bool:
                callback("run_once")
                return True

            worker = RelevanceHostProjectionMaintenanceWorker(
                reconcile=lambda: callback("reconcile"), run_once=run_once
            )
            try:
                worker.start()
                self.assertTrue(entered.wait(1))
                worker.begin_shutdown()
                worker.wake()
                stopped = executor.submit(worker.stop, timeout_seconds=None)
                with self.assertRaises(TimeoutError):
                    stopped.result(timeout=0.03)
                self.assertTrue(worker.snapshot.running)
                release.set()
                stopped.result(timeout=1)
                self.assertFalse(worker.snapshot.running)
                self.assertEqual(
                    calls,
                    ["reconcile"] if phase == "reconcile" else ["reconcile", "run_once"],
                )
            finally:
                release.set()
                worker.stop(timeout_seconds=1)

    def test_bounded_stop_does_not_claim_a_live_callback_has_settled(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def run_once() -> bool:
            entered.set()
            release.wait(2)
            return True

        worker = RelevanceHostProjectionMaintenanceWorker(reconcile=lambda: None, run_once=run_once)
        try:
            worker.start()
            self.assertTrue(entered.wait(1))
            with self.assertRaisesRegex(RelevanceMaintenanceWorkerUnavailable, "deadline"):
                worker.stop(timeout_seconds=0.01)
            self.assertTrue(worker.snapshot.running)
        finally:
            release.set()
            worker.stop(timeout_seconds=1)
        self.assertFalse(worker.snapshot.running)
        self.assertEqual(worker.snapshot.attempts_completed, 1)

    def test_shutdown_before_start_cannot_be_reversed_by_start_or_wake(self) -> None:
        for stop in (lambda worker: worker.begin_shutdown(), lambda worker: worker.stop()):
            calls: list[str] = []
            worker = RelevanceHostProjectionMaintenanceWorker(
                reconcile=lambda calls=calls: calls.append("reconcile"), run_once=lambda: False
            )
            stop(worker)
            worker.wake()
            with self.assertRaises(RelevanceMaintenanceWorkerUnavailable):
                worker.start()
            worker.stop(timeout_seconds=None)
            self.assertFalse(worker.snapshot.running)
            self.assertEqual(calls, [])

    def test_invalid_stop_timeout_does_not_fence_the_worker(self) -> None:
        for timeout in (False, 0, -1, 61, float("inf"), float("nan"), "5"):
            worker = RelevanceHostProjectionMaintenanceWorker(
                reconcile=lambda: None, run_once=lambda: False
            )
            with self.subTest(timeout=timeout):
                with self.assertRaises(RelevanceMaintenanceWorkerUnavailable):
                    worker.stop(timeout_seconds=timeout)
                try:
                    worker.start()
                finally:
                    worker.stop(timeout_seconds=1)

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

    def test_update_pause_can_fence_startup_but_cannot_reverse_shutdown(self):
        ran = threading.Event()
        worker = RelevanceHostProjectionMaintenanceWorker(reconcile=ran.set, run_once=lambda: False)
        hold = worker.pause_for_update()
        try:
            worker.start()
            worker.wake()
            self.assertFalse(ran.wait(0.03))
            self.assertTrue(worker.update_pause_settled(hold))
            worker.begin_shutdown()
            for operation in (
                lambda: worker.resume_after_update(hold),
                lambda: worker.update_pause_settled(hold),
                worker.pause_for_update,
            ):
                with self.assertRaises(RelevanceMaintenanceWorkerUnavailable):
                    operation()
            worker.wake()
        finally:
            worker.stop(timeout_seconds=1)
        self.assertFalse(ran.is_set())
        with self.assertRaises(RelevanceMaintenanceWorkerUnavailable):
            worker.start()

    def test_failure_of_paused_inflight_work_is_retained_without_retry(self):
        entered, release = threading.Event(), threading.Event()
        calls = []

        def attempt():
            calls.append("attempt")
            entered.set()
            if not release.wait(2):
                raise AssertionError("test callback was not released")
            raise RuntimeError("fixture uncertain provider outcome")

        worker = RelevanceHostProjectionMaintenanceWorker(reconcile=lambda: None, run_once=attempt)
        try:
            worker.start()
            self.assertTrue(entered.wait(1))
            hold = worker.pause_for_update()
            release.set()
            self._wait_for(lambda: worker.update_pause_settled(hold))
            self._wait_for(lambda: worker.snapshot.failures_observed == 1)
            worker.wake()
            time.sleep(0.03)
            self.assertEqual(calls, ["attempt"])
            self.assertEqual(worker.snapshot.attempts_completed, 0)
        finally:
            release.set()
            worker.stop(timeout_seconds=1)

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
