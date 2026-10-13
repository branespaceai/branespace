from __future__ import annotations

import asyncio
import inspect
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core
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
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path


class MemoryRevectorizationWakeWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        root = Path(temporary_directory.name)
        self.home = root / ".branespace"
        self.source_root = root / "plugins"
        self.source_root.mkdir()
        initialize_selected_core(self.home)
        self.provider = SQLiteConversationStorageProvider(database_path(self.home))
        self.mounted_runtime = load_and_mount_plugin_runtime(
            home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=(self.source_root,),
        )
        self.addAsyncCleanup(self.mounted_runtime.stop)

    async def test_start_requires_active_runtime_and_discovers_once_off_event_loop(self) -> None:
        main_thread = threading.get_ident()
        discovery_calls: list[tuple[bool, int, int]] = []

        def discover_startup_job_ids(
            _driver: _MemoryRevectorizationDriver,
            *,
            limit: int,
        ) -> _MemoryRevectorizationStartupDiscoveryResult:
            discovery_calls.append((self.mounted_runtime.started, threading.get_ident(), limit))
            return _completed_discovery()

        worker = self._worker()
        self.addAsyncCleanup(worker.stop)
        with patch.object(
            _MemoryRevectorizationDriver,
            "discover_startup_job_ids",
            discover_startup_job_ids,
        ):
            with self.assertRaisesRegex(
                MemoryRevectorizationWakeWorkerUnavailable,
                "wake worker is unavailable",
            ):
                await worker.start()
            self.assertEqual(discovery_calls, [])

            await self.mounted_runtime.start()
            await worker.start()
            await worker.start()

        self.assertEqual(len(discovery_calls), 1)
        runtime_started, discovery_thread, discovery_limit = discovery_calls[0]
        self.assertTrue(runtime_started)
        self.assertNotEqual(discovery_thread, main_thread)
        self.assertEqual(discovery_limit, 64)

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
        self.addAsyncCleanup(worker.stop)
        with (
            patch.object(
                _MemoryRevectorizationDriver,
                "discover_startup_job_ids",
                lambda _driver, *, limit: _completed_discovery(*job_ids),
            ),
            patch.object(_MemoryRevectorizationDriver, "wake_job", wake_job),
        ):
            await asyncio.wait_for(worker.start(), timeout=1.0)
            await asyncio.wait_for(first_started.wait(), timeout=1.0)
            self.assertEqual(calls, [job_ids[0]])

            release_first.set()
            await asyncio.wait_for(second_started.wait(), timeout=1.0)
            await worker.stop()

        self.assertEqual(calls, list(job_ids))

    async def test_exact_wake_is_dispatched_once_off_event_loop(self) -> None:
        await self.mounted_runtime.start()
        main_thread = threading.get_ident()
        wake_seen = asyncio.Event()
        loop = asyncio.get_running_loop()
        wake_calls: list[tuple[str, int]] = []
        job_id = str(uuid4())

        def wake_job(
            _driver: _MemoryRevectorizationDriver,
            *,
            job_id: str,
        ) -> _MemoryRevectorizationJobDriveResult:
            wake_calls.append((job_id, threading.get_ident()))
            loop.call_soon_threadsafe(wake_seen.set)
            return _unavailable_drive()

        worker = self._worker()
        self.addAsyncCleanup(worker.stop)
        with (
            patch.object(
                _MemoryRevectorizationDriver,
                "discover_startup_job_ids",
                lambda _driver, *, limit: _completed_discovery(),
            ),
            patch.object(_MemoryRevectorizationDriver, "wake_job", wake_job),
        ):
            await worker.start()
            submitted = worker.submit_wake(job_id=job_id)
            await asyncio.wait_for(wake_seen.wait(), timeout=1.0)
            await worker.stop()

        self.assertIs(submitted.state, MemoryRevectorizationWakeSubmissionState.ACCEPTED)
        self.assertEqual(wake_calls, [(job_id, wake_calls[0][1])])
        self.assertNotEqual(wake_calls[0][1], main_thread)

    async def test_discovery_exceeding_owned_queue_fails_before_provider_work(self) -> None:
        await self.mounted_runtime.start()
        job_ids = (str(uuid4()), str(uuid4()))
        calls: list[str] = []

        def wake_job(
            _driver: _MemoryRevectorizationDriver,
            *,
            job_id: str,
        ) -> _MemoryRevectorizationJobDriveResult:
            calls.append(job_id)
            return _unavailable_drive()

        worker = self._worker(queue_capacity=1)
        self.addAsyncCleanup(worker.stop)
        with (
            patch.object(
                _MemoryRevectorizationDriver,
                "discover_startup_job_ids",
                lambda _driver, *, limit: _completed_discovery(*job_ids),
            ),
            patch.object(_MemoryRevectorizationDriver, "wake_job", wake_job),
            self.assertRaisesRegex(
                MemoryRevectorizationWakeWorkerUnavailable,
                "wake worker is unavailable",
            ),
        ):
            await worker.start()

        self.assertEqual(calls, [])
        self.assertIs(
            worker.submit_wake(job_id=str(uuid4())).state,
            MemoryRevectorizationWakeSubmissionState.UNAVAILABLE,
        )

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
        self.addAsyncCleanup(worker.stop)
        with (
            patch.object(
                _MemoryRevectorizationDriver,
                "discover_startup_job_ids",
                lambda _driver, *, limit: _completed_discovery(),
            ),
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

    async def test_stop_discards_pending_wakeups_and_settles_only_in_flight(self) -> None:
        await self.mounted_runtime.start()
        loop = asyncio.get_running_loop()
        first_started = asyncio.Event()
        release = threading.Event()
        calls: list[str] = []
        job_ids = tuple(str(uuid4()) for _ in range(3))

        def wake_job(
            _driver: _MemoryRevectorizationDriver,
            *,
            job_id: str,
        ) -> _MemoryRevectorizationJobDriveResult:
            calls.append(job_id)
            if len(calls) == 1:
                loop.call_soon_threadsafe(first_started.set)
                release.wait(timeout=2.0)
            return _unavailable_drive()

        worker = self._worker(queue_capacity=1)
        self.addAsyncCleanup(worker.stop)
        with (
            patch.object(
                _MemoryRevectorizationDriver,
                "discover_startup_job_ids",
                lambda _driver, *, limit: _completed_discovery(),
            ),
            patch.object(_MemoryRevectorizationDriver, "wake_job", wake_job),
        ):
            await worker.start()
            first = worker.submit_wake(job_id=job_ids[0])
            await asyncio.wait_for(first_started.wait(), timeout=1.0)
            second = worker.submit_wake(job_id=job_ids[1])
            excess = worker.submit_wake(job_id=job_ids[2])
            stop_task = asyncio.create_task(worker.stop())
            await asyncio.sleep(0)
            self.assertFalse(stop_task.done())
            release.set()
            await stop_task

        self.assertIs(first.state, MemoryRevectorizationWakeSubmissionState.ACCEPTED)
        self.assertIs(second.state, MemoryRevectorizationWakeSubmissionState.ACCEPTED)
        self.assertIs(excess.state, MemoryRevectorizationWakeSubmissionState.QUEUE_FULL)
        self.assertEqual(calls, [job_ids[0]])

    async def test_cancelled_stop_settles_in_flight_driver_before_propagating(self) -> None:
        await self.mounted_runtime.start()
        loop = asyncio.get_running_loop()
        wake_started = asyncio.Event()
        release_wake = threading.Event()
        wake_finished = threading.Event()
        job_ids = (str(uuid4()), str(uuid4()))
        calls: list[str] = []

        def wake_job(
            _driver: _MemoryRevectorizationDriver,
            *,
            job_id: str,
        ) -> _MemoryRevectorizationJobDriveResult:
            calls.append(job_id)
            loop.call_soon_threadsafe(wake_started.set)
            release_wake.wait(timeout=2.0)
            wake_finished.set()
            return _unavailable_drive()

        worker = self._worker()
        self.addAsyncCleanup(worker.stop)
        with (
            patch.object(
                _MemoryRevectorizationDriver,
                "discover_startup_job_ids",
                lambda _driver, *, limit: _completed_discovery(),
            ),
            patch.object(_MemoryRevectorizationDriver, "wake_job", wake_job),
        ):
            await worker.start()
            worker.submit_wake(job_id=job_ids[0])
            await asyncio.wait_for(wake_started.wait(), timeout=1.0)
            pending = worker.submit_wake(job_id=job_ids[1])
            self.assertIs(pending.state, MemoryRevectorizationWakeSubmissionState.ACCEPTED)

            stop_task = asyncio.create_task(worker.stop())
            await asyncio.sleep(0)
            stop_task.cancel()
            await asyncio.sleep(0)
            self.assertFalse(stop_task.done())
            stop_task.cancel()
            await asyncio.sleep(0)
            self.assertFalse(stop_task.done())

            release_wake.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(stop_task, timeout=1.0)

        self.assertTrue(wake_finished.is_set())
        self.assertEqual(calls, [job_ids[0]])
        self.assertIs(
            worker.submit_wake(job_id=str(uuid4())).state,
            MemoryRevectorizationWakeSubmissionState.UNAVAILABLE,
        )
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
        self.addAsyncCleanup(worker.stop)
        with (
            patch.object(
                _MemoryRevectorizationDriver,
                "discover_startup_job_ids",
                lambda _driver, *, limit: _completed_discovery(),
            ),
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
            with self.assertRaises(_FatalDriverSignal):
                await worker.stop()

        await worker.stop()

    async def test_failed_startup_discovery_is_terminal_and_fail_closed(self) -> None:
        await self.mounted_runtime.start()
        calls = 0

        def discover_startup_job_ids(
            _driver: _MemoryRevectorizationDriver,
            *,
            limit: int,
        ) -> _MemoryRevectorizationStartupDiscoveryResult:
            nonlocal calls
            calls += 1
            return _unavailable_discovery()

        worker = self._worker()
        self.addAsyncCleanup(worker.stop)
        with patch.object(
            _MemoryRevectorizationDriver,
            "discover_startup_job_ids",
            discover_startup_job_ids,
        ):
            with self.assertRaisesRegex(
                MemoryRevectorizationWakeWorkerUnavailable,
                "wake worker is unavailable",
            ):
                await worker.start()
            with self.assertRaisesRegex(
                MemoryRevectorizationWakeWorkerUnavailable,
                "wake worker is unavailable",
            ):
                await worker.start()

        self.assertEqual(calls, 1)
        unavailable = worker.submit_wake(job_id=str(uuid4()))
        self.assertIs(
            unavailable.state,
            MemoryRevectorizationWakeSubmissionState.UNAVAILABLE,
        )
        await worker.stop()
        await worker.stop()

    async def test_invalid_cross_thread_and_stopped_submissions_fail_closed(self) -> None:
        await self.mounted_runtime.start()
        job_id = str(uuid4())
        worker = self._worker()
        self.addAsyncCleanup(worker.stop)
        before_start = worker.submit_wake(job_id=job_id)
        invalid = worker.submit_wake(job_id="not-a-job-id")

        with patch.object(
            _MemoryRevectorizationDriver,
            "discover_startup_job_ids",
            lambda _driver, *, limit: _completed_discovery(),
        ):
            await worker.start()
            cross_thread = await asyncio.to_thread(worker.submit_wake, job_id=job_id)
            await worker.stop()

        after_stop = worker.submit_wake(job_id=job_id)
        self.assertIs(
            before_start.state,
            MemoryRevectorizationWakeSubmissionState.UNAVAILABLE,
        )
        self.assertIs(invalid.state, MemoryRevectorizationWakeSubmissionState.INPUT_INVALID)
        self.assertIs(
            cross_thread.state,
            MemoryRevectorizationWakeSubmissionState.UNAVAILABLE,
        )
        self.assertIs(
            after_stop.state,
            MemoryRevectorizationWakeSubmissionState.UNAVAILABLE,
        )

    async def test_empty_plugin_catalog_has_a_valid_worker_lifecycle(self) -> None:
        empty_runtime = load_and_mount_plugin_runtime(
            home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=(),
        )
        self.addAsyncCleanup(empty_runtime.stop)
        worker = MemoryRevectorizationWakeWorker(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=empty_runtime,
        )
        self.addAsyncCleanup(worker.stop)

        await empty_runtime.start()
        await worker.start()
        await worker.stop()

    async def test_results_repr_and_surface_remain_content_free_and_event_driven(self) -> None:
        worker = self._worker()
        self.addAsyncCleanup(worker.stop)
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

    def _worker(self, *, queue_capacity: int = 64) -> MemoryRevectorizationWakeWorker:
        return MemoryRevectorizationWakeWorker(
            app_home=self.home,
            plugin_source_roots=(self.source_root,),
            mounted_runtime=self.mounted_runtime,
            queue_capacity=queue_capacity,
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
