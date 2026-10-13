from __future__ import annotations

import asyncio
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.server.features.memory.composition import (
    AppMemoryRevectorizationEndpoint,
    AppMemoryRevectorizationLifespan,
)
from branespace.app.services.memory.revectorizations.execution.wake_worker import (
    MemoryRevectorizationWakeSubmissionResult,
    MemoryRevectorizationWakeSubmissionState,
    MemoryRevectorizationWakeWorkerUnavailable,
)
from branespace.surfaces.http.features.memory.contracts import (
    MemoryRevectorizationCancelProjection,
    MemoryRevectorizationStartProjection,
    MemoryRevectorizationStatusProjection,
)
from tests.support.memory.revectorization.http import (
    JOB_ID,
    _cancel_projection,
    _start_projection,
    _status_projection,
)


class ServerMemoryRevectorizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_lifespan_orders_runtime_recovery_and_shutdown(self) -> None:
        events: list[str] = []
        runtime = _LifecycleRuntime(events)
        worker = _LifecycleWorker(events)
        lifespan = AppMemoryRevectorizationLifespan(
            mounted_runtime=runtime,  # type: ignore[arg-type]
            wake_worker=worker,
        )

        await lifespan.start()
        await lifespan.stop()

        self.assertEqual(
            events,
            ["runtime.start", "worker.start", "worker.stop", "runtime.stop"],
        )
        self.assertNotIn("/tmp", repr(lifespan))

    async def test_lifespan_rolls_back_runtime_when_configured_lane_is_unavailable(
        self,
    ) -> None:
        events: list[str] = []
        runtime = _LifecycleRuntime(events)
        worker = _UnavailableLifecycleWorker(events)
        lifespan = AppMemoryRevectorizationLifespan(
            mounted_runtime=runtime,  # type: ignore[arg-type]
            wake_worker=worker,
        )

        with self.assertRaisesRegex(
            MemoryRevectorizationWakeWorkerUnavailable,
            "fixture unavailable",
        ):
            await lifespan.start()

        self.assertEqual(
            events,
            ["runtime.start", "worker.start", "runtime.stop"],
        )

    async def test_start_runs_off_loop_and_only_fresh_queue_submits_a_wake(self) -> None:
        worker = _WakeWorker()
        endpoint = _endpoint(worker)
        command_threads: list[int] = []

        def command(**_kwargs: object) -> object:
            command_threads.append(threading.get_ident())
            return object()

        with (
            patch(
                "branespace.app.server.features.memory.composition."
                "_start_memory_revectorization_from_local_http",
                side_effect=command,
            ),
            patch(
                "branespace.app.server.features.memory.composition.start_projection_from_result",
                return_value=_start_projection(),
            ),
        ):
            projection = await endpoint.start(**_start_arguments())

        self.assertIs(type(projection), MemoryRevectorizationStartProjection)
        self.assertNotEqual(command_threads, [threading.get_ident()])
        self.assertEqual(worker.job_ids, [JOB_ID])
        self.assertTrue(worker.called_with_running_loop)

        worker.job_ids.clear()
        with (
            patch(
                "branespace.app.server.features.memory.composition."
                "_start_memory_revectorization_from_local_http",
                return_value=object(),
            ),
            patch(
                "branespace.app.server.features.memory.composition.start_projection_from_result",
                return_value=_start_projection(
                    result_state="duplicate_completed",
                    result_reason="duplicate completed",
                ),
            ),
        ):
            duplicate = await endpoint.start(**_start_arguments())

        self.assertEqual(duplicate.result_state, "duplicate_completed")
        self.assertEqual(worker.job_ids, [])

    async def test_cancel_submits_only_fresh_cancel_or_cutover_outcomes(self) -> None:
        worker = _WakeWorker()
        endpoint = _endpoint(worker)

        for result_state in ("already_requested", "cancel_requested", "cutover_won"):
            with (
                self.subTest(result_state=result_state),
                patch(
                    "branespace.app.server.features.memory.composition."
                    "_cancel_memory_revectorization_from_local_http",
                    return_value=object(),
                ),
                patch(
                    "branespace.app.server.features.memory.composition.cancel_projection_from_result",
                    return_value=_cancel_projection(
                        result_state=result_state,
                        result_reason=result_state,
                    ),
                ),
            ):
                projection = await endpoint.cancel(**_cancel_arguments())
            self.assertIs(type(projection), MemoryRevectorizationCancelProjection)

        self.assertEqual(worker.job_ids, [JOB_ID, JOB_ID, JOB_ID])

        for result_state in (
            "already_terminal",
            "duplicate_completed",
            "duplicate_in_progress",
        ):
            with (
                self.subTest(result_state=result_state),
                patch(
                    "branespace.app.server.features.memory.composition."
                    "_cancel_memory_revectorization_from_local_http",
                    return_value=object(),
                ),
                patch(
                    "branespace.app.server.features.memory.composition.cancel_projection_from_result",
                    return_value=_cancel_projection(
                        result_state=result_state,
                        result_reason=result_state,
                    ),
                ),
            ):
                await endpoint.cancel(**_cancel_arguments())

        self.assertEqual(worker.job_ids, [JOB_ID, JOB_ID, JOB_ID])

    async def test_status_runs_off_loop_without_submitting_a_wake(self) -> None:
        worker = _WakeWorker()
        endpoint = _endpoint(worker)
        command_threads: list[int] = []

        def query(**_kwargs: object) -> object:
            command_threads.append(threading.get_ident())
            return object()

        with (
            patch(
                "branespace.app.server.features.memory.composition.get_memory_revectorization_status",
                side_effect=query,
            ),
            patch(
                "branespace.app.server.features.memory.composition.status_projection_from_result",
                return_value=_status_projection(),
            ),
        ):
            projection = await endpoint.status(job_id=JOB_ID)

        self.assertIs(type(projection), MemoryRevectorizationStatusProjection)
        self.assertNotEqual(command_threads, [threading.get_ident()])
        self.assertEqual(worker.job_ids, [])

    async def test_cancelled_start_settles_command_and_submits_committed_wake(self) -> None:
        worker = _WakeWorker()
        endpoint = _endpoint(worker)
        barrier = _ThreadCallBarrier()
        self.addCleanup(barrier.release.set)

        with (
            patch(
                "branespace.app.server.features.memory.composition."
                "_start_memory_revectorization_from_local_http",
                side_effect=barrier,
            ),
            patch(
                "branespace.app.server.features.memory.composition.start_projection_from_result",
                return_value=_start_projection(),
            ),
        ):
            request_task = asyncio.create_task(endpoint.start(**_start_arguments()))
            await _wait_for_thread_event(barrier.entered)

            request_task.cancel()
            await asyncio.sleep(0)

            self.assertFalse(request_task.done())
            self.assertFalse(barrier.finished.is_set())
            self.assertEqual(worker.job_ids, [])

            barrier.release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(request_task, timeout=2)

        self.assertTrue(barrier.finished.is_set())
        self.assertEqual(worker.job_ids, [JOB_ID])

    async def test_cancelled_cancel_settles_command_and_submits_committed_wake(self) -> None:
        worker = _WakeWorker()
        endpoint = _endpoint(worker)
        barrier = _ThreadCallBarrier()
        self.addCleanup(barrier.release.set)

        with (
            patch(
                "branespace.app.server.features.memory.composition."
                "_cancel_memory_revectorization_from_local_http",
                side_effect=barrier,
            ),
            patch(
                "branespace.app.server.features.memory.composition.cancel_projection_from_result",
                return_value=_cancel_projection(
                    result_state="cutover_won",
                    result_reason="cutover_won",
                ),
            ),
        ):
            request_task = asyncio.create_task(endpoint.cancel(**_cancel_arguments()))
            await _wait_for_thread_event(barrier.entered)

            request_task.cancel()
            await asyncio.sleep(0)

            self.assertFalse(request_task.done())
            self.assertFalse(barrier.finished.is_set())
            self.assertEqual(worker.job_ids, [])

            barrier.release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(request_task, timeout=2)

        self.assertTrue(barrier.finished.is_set())
        self.assertEqual(worker.job_ids, [JOB_ID])

    async def test_cancelled_status_settles_read_without_submitting_a_wake(self) -> None:
        worker = _WakeWorker()
        endpoint = _endpoint(worker)
        barrier = _ThreadCallBarrier()
        self.addCleanup(barrier.release.set)

        with (
            patch(
                "branespace.app.server.features.memory.composition.get_memory_revectorization_status",
                side_effect=barrier,
            ),
            patch(
                "branespace.app.server.features.memory.composition.status_projection_from_result",
                return_value=_status_projection(),
            ),
        ):
            request_task = asyncio.create_task(endpoint.status(job_id=JOB_ID))
            await _wait_for_thread_event(barrier.entered)

            request_task.cancel()
            await asyncio.sleep(0)

            self.assertFalse(request_task.done())
            self.assertFalse(barrier.finished.is_set())

            barrier.release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(request_task, timeout=2)

        self.assertTrue(barrier.finished.is_set())
        self.assertEqual(worker.job_ids, [])


class _WakeWorker:
    def __init__(self) -> None:
        self.job_ids: list[str] = []
        self.called_with_running_loop = False

    def submit_wake(self, *, job_id: str) -> MemoryRevectorizationWakeSubmissionResult:
        asyncio.get_running_loop()
        self.called_with_running_loop = True
        self.job_ids.append(job_id)
        return MemoryRevectorizationWakeSubmissionResult(
            state=MemoryRevectorizationWakeSubmissionState.ACCEPTED
        )


class _ThreadCallBarrier:
    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()

    def __call__(self, **_kwargs: object) -> object:
        self.entered.set()
        try:
            if not self.release.wait(timeout=2):
                raise AssertionError("thread call barrier timed out")
            return object()
        finally:
            self.finished.set()


class _LifecycleRuntime:
    def __init__(self, events: list[str]) -> None:
        self._events = events

    async def start(self) -> None:
        self._events.append("runtime.start")

    async def stop(self) -> None:
        self._events.append("runtime.stop")


class _LifecycleWorker(_WakeWorker):
    def __init__(self, events: list[str]) -> None:
        super().__init__()
        self._events = events

    async def start(self) -> None:
        self._events.append("worker.start")

    async def stop(self) -> None:
        self._events.append("worker.stop")


class _UnavailableLifecycleWorker(_LifecycleWorker):
    async def start(self) -> None:
        self._events.append("worker.start")
        raise MemoryRevectorizationWakeWorkerUnavailable("fixture unavailable")


def _endpoint(worker: _WakeWorker) -> AppMemoryRevectorizationEndpoint:
    return AppMemoryRevectorizationEndpoint(
        storage_provider=object(),
        app_home=Path("/tmp/memory-revectorization-http"),
        plugin_source_roots=(Path("/tmp/plugins"),),
        mounted_runtime=object(),  # type: ignore[arg-type]
        wake_worker=worker,
    )


def _start_arguments() -> dict[str, str]:
    return {
        "authority_scope": "test-scope",
        "idempotency_key": "memory-http-request-1",
        "memory_provider_id": "memory.default",
        "memory_scope_id": "agent.memory.scope.default.v1",
        "expected_settings_revision": "settings-revision-1",
    }


def _cancel_arguments() -> dict[str, str]:
    return {
        "authority_scope": "test-scope",
        "idempotency_key": "memory-http-cancel-1",
        "job_id": JOB_ID,
    }


async def _wait_for_thread_event(event: threading.Event) -> None:
    for _ in range(200):
        if event.is_set():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("thread call did not reach its barrier")


if __name__ == "__main__":
    unittest.main()
