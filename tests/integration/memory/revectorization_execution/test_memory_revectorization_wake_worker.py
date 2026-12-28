from __future__ import annotations

import asyncio
import inspect
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.runtime import (
    load_and_mount_plugin_runtime,
)
from branespace.app.services.memory.revectorizations.execution.driver import (
    _MemoryRevectorizationDriver,
    _MemoryRevectorizationJobDriveResult,
    _MemoryRevectorizationJobDriveState,
    _MemoryRevectorizationStartupDiscoveryResult,
    _MemoryRevectorizationStartupDiscoveryState,
)
from branespace.app.services.memory.revectorizations.execution.wake_worker import (
    MemoryRevectorizationWakeSubmissionResult,
    MemoryRevectorizationWakeSubmissionState,
    MemoryRevectorizationWakeWorker,
    MemoryRevectorizationWakeWorkerUnavailable,
)
from tests.support.substrate.home import initialized_home


class MemoryRevectorizationWakeWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source_root = root / "plugins"
        self.source_root.mkdir()
        self.home = initialized_home(root)
        self.mounted_runtime = load_and_mount_plugin_runtime(
            home=self.home,
            plugin_source_roots=(self.source_root,),
        )
        self.addAsyncCleanup(self.mounted_runtime.stop)

    async def test_start_enqueues_recovered_ids_and_returns_before_serial_work_finishes(
        self,
    ) -> None:
        await self.mounted_runtime.start()
        loop = asyncio.get_running_loop()
        first_started = asyncio.Event()
        second_started = asyncio.Event()
        release_first = threading.Event()
        job_ids = (str(uuid4()), str(uuid4()))
        calls: list[str] = []

        def wake_job(
            _driver: _MemoryRevectorizationDriver,
            *,
            job_id: str,
        ) -> _MemoryRevectorizationJobDriveResult:
            calls.append(job_id)
            if len(calls) == 1:
                loop.call_soon_threadsafe(first_started.set)
                release_first.wait(timeout=2.0)
            else:
                loop.call_soon_threadsafe(second_started.set)
            return _unavailable_drive()

        worker = self._worker(queue_capacity=2)
        with (
            _patch_startup_jobs(*job_ids),
            patch.object(_MemoryRevectorizationDriver, "wake_job", wake_job),
        ):
            await asyncio.wait_for(worker.start(), timeout=1.0)
            await asyncio.wait_for(first_started.wait(), timeout=1.0)
            self.assertEqual(calls, [job_ids[0]])

            release_first.set()
            await asyncio.wait_for(second_started.wait(), timeout=1.0)
            await worker.stop()

        self.assertEqual(calls, list(job_ids))

    async def test_blocking_driver_does_not_block_loop_and_stop_settles_it_first(self) -> None:
        await self.mounted_runtime.start()
        loop = asyncio.get_running_loop()
        wake_started = asyncio.Event()
        release_wake = threading.Event()
        order: list[str] = []
        job_id = str(uuid4())

        def wake_job(
            _driver: _MemoryRevectorizationDriver,
            *,
            job_id: str,
        ) -> _MemoryRevectorizationJobDriveResult:
            loop.call_soon_threadsafe(wake_started.set)
            release_wake.wait(timeout=2.0)
            order.append("wake_finished")
            return _unavailable_drive()

        worker = self._worker()
        with (
            _patch_startup_jobs(),
            patch.object(_MemoryRevectorizationDriver, "wake_job", wake_job),
        ):
            await worker.start()
            worker.submit_wake(job_id=job_id)
            await asyncio.wait_for(wake_started.wait(), timeout=1.0)

            heartbeat = asyncio.Event()
            loop.call_soon(heartbeat.set)
            await asyncio.wait_for(heartbeat.wait(), timeout=0.2)

            stop_task = asyncio.create_task(worker.stop())
            await asyncio.sleep(0)
            self.assertFalse(stop_task.done())
            rejected = worker.submit_wake(job_id=str(uuid4()))
            self.assertIs(
                rejected.state,
                MemoryRevectorizationWakeSubmissionState.UNAVAILABLE,
            )

            release_wake.set()
            await asyncio.wait_for(stop_task, timeout=1.0)
            order.append("worker_stopped")

        await self.mounted_runtime.stop()
        order.append("runtime_stopped")
        self.assertEqual(order, ["wake_finished", "worker_stopped", "runtime_stopped"])
        await worker.stop()

    async def test_driver_base_exception_fails_worker_and_surfaces_on_stop(self) -> None:
        class _FatalDriverSignal(BaseException):
            pass

        await self.mounted_runtime.start()
        loop = asyncio.get_running_loop()
        driver_returned = asyncio.Event()
        job_id = str(uuid4())

        def wake_job(
            _driver: _MemoryRevectorizationDriver,
            *,
            job_id: str,
        ) -> _MemoryRevectorizationJobDriveResult:
            loop.call_soon_threadsafe(driver_returned.set)
            raise _FatalDriverSignal

        worker = self._worker()
        with (
            _patch_startup_jobs(),
            patch.object(_MemoryRevectorizationDriver, "wake_job", wake_job),
        ):
            await worker.start()
            consumer_done = asyncio.Event()
            consumer_task = worker._consumer_task
            assert consumer_task is not None
            consumer_task.add_done_callback(lambda _task: consumer_done.set())
            worker.submit_wake(job_id=job_id)
            await asyncio.wait_for(driver_returned.wait(), timeout=1.0)
            await asyncio.wait_for(consumer_done.wait(), timeout=1.0)
            rejected = worker.submit_wake(job_id=str(uuid4()))
            self.assertIs(
                rejected.state,
                MemoryRevectorizationWakeSubmissionState.UNAVAILABLE,
            )
            with self.assertRaises(MemoryRevectorizationWakeWorkerUnavailable):
                await worker.try_pause_for_update()
            with self.assertRaises(_FatalDriverSignal):
                await worker.stop()

        await worker.stop()

    async def test_results_repr_and_surface_remain_content_free_and_event_driven(self) -> None:
        worker = self._worker()
        job_id = str(uuid4())
        result = worker.submit_wake(job_id=job_id)

        for value in (worker, result):
            rendered = repr(value)
            self.assertNotIn(job_id, rendered)
            self.assertNotIn(str(self.home), rendered)
            self.assertNotIn(str(self.source_root), rendered)
        with self.assertRaisesRegex(
            ValueError,
            "wake submission result is invalid",
        ):
            MemoryRevectorizationWakeSubmissionResult(state="accepted")  # type: ignore[arg-type]

        source = inspect.getsource(MemoryRevectorizationWakeWorker)
        for forbidden in ("asyncio.sleep", "call_later", "call_at", "run_forever"):
            self.assertNotIn(forbidden, source)
        self.assertEqual(
            tuple(inspect.signature(MemoryRevectorizationWakeWorker.submit_wake).parameters),
            ("self", "job_id"),
        )

    async def test_update_probe_race_and_cancellation_do_not_lose_command_wake(self):
        await self.mounted_runtime.start()
        loop = asyncio.get_running_loop()
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                entered, release = asyncio.Event(), threading.Event()
                calls, scans = [], []
                job_id = str(uuid4())

                def discover(_driver, *, limit, entered=entered, release=release, scans=scans):
                    scans.append(limit)
                    if len(scans) > 1:
                        loop.call_soon_threadsafe(entered.set)
                        release.wait(3)
                    return _completed_discovery()

                def wake(_driver, *, job_id, calls=calls):
                    calls.append(job_id)
                    return _unavailable_drive()

                worker = self._worker()
                with (
                    patch.object(
                        _MemoryRevectorizationDriver, "discover_startup_job_ids", discover
                    ),
                    patch.object(_MemoryRevectorizationDriver, "wake_job", wake),
                ):
                    await worker.start()
                    probe = asyncio.create_task(worker.try_pause_for_update())
                    try:
                        await asyncio.wait_for(entered.wait(), 1)
                        self.assertIs(
                            worker.submit_wake(job_id=job_id).state,
                            MemoryRevectorizationWakeSubmissionState.ACCEPTED,
                        )
                        if cancelled:
                            probe.cancel()
                            await asyncio.sleep(0)
                            probe.cancel()
                        await asyncio.sleep(0)
                        self.assertFalse(probe.done())
                        self.assertEqual(calls, [])
                    finally:
                        release.set()
                    if cancelled:
                        with self.assertRaises(asyncio.CancelledError):
                            await asyncio.wait_for(probe, 1)
                    else:
                        self.assertIsNone(await asyncio.wait_for(probe, 1))
                    await asyncio.wait_for(worker._queue.join(), 1)
                    self.assertEqual(calls, [job_id])
                    await worker.stop()

    async def test_update_requires_fresh_empty_durable_scan_without_replaying_jobs(self):
        await self.mounted_runtime.start()
        for discovery in (
            _completed_discovery(str(uuid4())),
            _unavailable_discovery(),
            object(),
            RuntimeError("private-probe-error"),
        ):
            with self.subTest(discovery=type(discovery).__name__):
                worker = self._worker()
                with (
                    patch.object(
                        _MemoryRevectorizationDriver,
                        "discover_startup_job_ids",
                        side_effect=[_completed_discovery(), discovery, _completed_discovery()],
                    ),
                    patch.object(_MemoryRevectorizationDriver, "wake_job") as wake,
                ):
                    await worker.start()
                    if (
                        type(discovery) is _MemoryRevectorizationStartupDiscoveryResult
                        and discovery.job_ids
                    ):
                        self.assertIsNone(await worker.try_pause_for_update())
                    else:
                        with self.assertRaises(MemoryRevectorizationWakeWorkerUnavailable) as error:
                            await worker.try_pause_for_update()
                        self.assertNotIn("private-probe-error", str(error.exception))
                    hold = await worker.try_pause_for_update()
                    self.assertIsNotNone(hold)
                    self.assertTrue(worker.seal_for_update(hold))
                    wake.assert_not_called()
                    await worker.stop()

    async def test_update_handles_and_owner_are_exact_and_stop_stays_irreversible(self):
        await self.mounted_runtime.start()
        worker = self._worker()
        with self.assertRaises(MemoryRevectorizationWakeWorkerUnavailable):
            await worker.try_pause_for_update()
        with (
            patch.object(
                _MemoryRevectorizationDriver,
                "discover_startup_job_ids",
                return_value=_completed_discovery(),
            ),
            patch.object(_MemoryRevectorizationDriver, "wake_job") as wake,
        ):
            await worker.start()
            hold = await worker.try_pause_for_update()
            with self.assertRaises(MemoryRevectorizationWakeWorkerUnavailable):
                await worker.try_pause_for_update()
            for invalid in (None, object()):
                for operation in (
                    worker.resume_after_update,
                    worker.seal_for_update,
                    worker.update_pause_settled,
                ):
                    with self.assertRaises(MemoryRevectorizationWakeWorkerUnavailable):
                        operation(invalid)
            with self.assertRaises(MemoryRevectorizationWakeWorkerUnavailable):
                await asyncio.to_thread(worker.resume_after_update, hold)
            worker.resume_after_update(hold)
            later = await worker.try_pause_for_update()
            with self.assertRaises(MemoryRevectorizationWakeWorkerUnavailable):
                worker.resume_after_update(hold)
            worker.submit_wake(job_id=str(uuid4()))
            await asyncio.sleep(0)
            await asyncio.wait_for(worker.stop(), 1)
            with self.assertRaises(MemoryRevectorizationWakeWorkerUnavailable):
                worker.resume_after_update(later)
            with self.assertRaises(MemoryRevectorizationWakeWorkerUnavailable):
                await worker.try_pause_for_update()
            wake.assert_not_called()

    def _worker(self, *, queue_capacity: int = 64) -> MemoryRevectorizationWakeWorker:
        worker = MemoryRevectorizationWakeWorker(
            app_home=self.home,
            plugin_source_roots=(self.source_root,),
            mounted_runtime=self.mounted_runtime,
            queue_capacity=queue_capacity,
        )
        self.addAsyncCleanup(worker.stop)
        return worker


def _patch_startup_jobs(*job_ids: str):
    return patch.object(
        _MemoryRevectorizationDriver,
        "discover_startup_job_ids",
        lambda _driver, *, limit: _completed_discovery(*job_ids),
    )


def _completed_discovery(
    *job_ids: str,
) -> _MemoryRevectorizationStartupDiscoveryResult:
    return _MemoryRevectorizationStartupDiscoveryResult(
        state=_MemoryRevectorizationStartupDiscoveryState.COMPLETED,
        job_ids=job_ids,
    )


def _unavailable_discovery() -> _MemoryRevectorizationStartupDiscoveryResult:
    return _MemoryRevectorizationStartupDiscoveryResult(
        state=_MemoryRevectorizationStartupDiscoveryState.UNAVAILABLE,
        job_ids=(),
    )


def _unavailable_drive() -> _MemoryRevectorizationJobDriveResult:
    return _MemoryRevectorizationJobDriveResult(
        state=_MemoryRevectorizationJobDriveState.UNAVAILABLE,
        runner_attempt_count=0,
    )


if __name__ == "__main__":
    unittest.main()
