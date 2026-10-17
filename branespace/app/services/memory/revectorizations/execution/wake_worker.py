from __future__ import annotations

import asyncio
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutProvisioner

from .driver import (
    _MemoryRevectorizationDriver,
    _MemoryRevectorizationStartupDiscoveryResult,
    _MemoryRevectorizationStartupDiscoveryState,
    _require_job_id,
)

__all__ = (
    "MemoryRevectorizationWakeSubmissionResult",
    "MemoryRevectorizationWakeSubmissionState",
    "MemoryRevectorizationWakeWorker",
    "MemoryRevectorizationWakeWorkerUnavailable",
)

_DEFAULT_QUEUE_CAPACITY = 64
_MAX_QUEUE_CAPACITY = 64
_STOP = object()
_UNAVAILABLE_MESSAGE = "Memory revectorization wake worker is unavailable."


class MemoryRevectorizationWakeSubmissionState(StrEnum):
    ACCEPTED = "accepted"
    INPUT_INVALID = "input_invalid"
    QUEUE_FULL = "queue_full"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizationWakeSubmissionResult:
    """Content-free admission result for one exact durable Job wakeup."""

    state: MemoryRevectorizationWakeSubmissionState

    def __post_init__(self) -> None:
        if type(self.state) is not MemoryRevectorizationWakeSubmissionState:
            raise ValueError("Memory revectorization wake submission result is invalid.")

    def __repr__(self) -> str:
        return "<Memory revectorization wake submission result>"


class MemoryRevectorizationWakeWorkerUnavailable(RuntimeError):
    pass


class _MemoryRevectorizationWakeWorkerState(StrEnum):
    NEW = "new"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


class MemoryRevectorizationWakeWorker:
    """One event-driven, operation-specific server wake lane.

    The worker owns no scheduler, polling loop, retry clock, or provider
    selection. Durable recovery stays in the synchronous revectorization
    driver; this process-local service only moves its bounded startup snapshot
    and exact command wakeups off the server event loop.
    """

    __slots__ = (
        "_consumer_task",
        "_driver",
        "_fatal_base_exception",
        "_lifecycle_lock",
        "_mounted_runtime",
        "_owner_loop",
        "_queue",
        "_state",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: MountedPluginRuntime,
        queue_capacity: int = _DEFAULT_QUEUE_CAPACITY,
        native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
    ) -> None:
        if (
            type(queue_capacity) is not int
            or queue_capacity < 1
            or queue_capacity > _MAX_QUEUE_CAPACITY
            or isinstance(plugin_source_roots, str | bytes | Path)
        ):
            raise ValueError(_UNAVAILABLE_MESSAGE)
        try:
            source_roots = tuple(plugin_source_roots)
            driver = _MemoryRevectorizationDriver(
                native_vector_layouts=native_vector_layouts,
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
            )
        except Exception:
            raise ValueError(_UNAVAILABLE_MESSAGE) from None
        self._driver = driver
        self._mounted_runtime = mounted_runtime
        self._queue: asyncio.Queue[str | object] = asyncio.Queue(maxsize=queue_capacity)
        self._lifecycle_lock = asyncio.Lock()
        self._consumer_task: asyncio.Task[None] | None = None
        self._fatal_base_exception: BaseException | None = None
        self._owner_loop: asyncio.AbstractEventLoop | None = None
        self._state = _MemoryRevectorizationWakeWorkerState.NEW

    def __repr__(self) -> str:
        return "<Memory revectorization wake worker>"

    async def start(self) -> None:
        """Discover one bounded recovery snapshot, then admit exact wakeups."""

        running_loop = asyncio.get_running_loop()
        async with self._lifecycle_lock:
            if self._state is _MemoryRevectorizationWakeWorkerState.RUNNING:
                if self._owner_loop is not running_loop:
                    raise MemoryRevectorizationWakeWorkerUnavailable(_UNAVAILABLE_MESSAGE)
                return
            if self._state is not _MemoryRevectorizationWakeWorkerState.NEW:
                raise MemoryRevectorizationWakeWorkerUnavailable(_UNAVAILABLE_MESSAGE)
            if not self._mounted_runtime.started:
                raise MemoryRevectorizationWakeWorkerUnavailable(_UNAVAILABLE_MESSAGE)

            self._owner_loop = running_loop
            self._state = _MemoryRevectorizationWakeWorkerState.STARTING
            discovery_task = asyncio.create_task(
                asyncio.to_thread(
                    self._driver.discover_startup_job_ids,
                    limit=self._queue.maxsize,
                ),
                name="memory-revectorization-startup-discovery",
            )
            try:
                discovery = await asyncio.shield(discovery_task)
            except asyncio.CancelledError:
                await _settle_task(discovery_task)
                self._state = _MemoryRevectorizationWakeWorkerState.FAILED
                raise
            except Exception:
                self._state = _MemoryRevectorizationWakeWorkerState.FAILED
                raise MemoryRevectorizationWakeWorkerUnavailable(_UNAVAILABLE_MESSAGE) from None
            except BaseException:
                self._state = _MemoryRevectorizationWakeWorkerState.FAILED
                raise

            if (
                type(discovery) is not _MemoryRevectorizationStartupDiscoveryResult
                or discovery.state is not _MemoryRevectorizationStartupDiscoveryState.COMPLETED
                or len(discovery.job_ids) > self._queue.maxsize
            ):
                self._state = _MemoryRevectorizationWakeWorkerState.FAILED
                raise MemoryRevectorizationWakeWorkerUnavailable(_UNAVAILABLE_MESSAGE)

            try:
                for job_id in discovery.job_ids:
                    self._queue.put_nowait(job_id)
            except asyncio.QueueFull:
                self._discard_pending_wakeups()
                self._state = _MemoryRevectorizationWakeWorkerState.FAILED
                raise MemoryRevectorizationWakeWorkerUnavailable(_UNAVAILABLE_MESSAGE) from None
            consumer_task = asyncio.create_task(
                self._consume_wakeups(),
                name="memory-revectorization-wake-consumer",
            )
            consumer_task.add_done_callback(self._record_consumer_completion)
            self._consumer_task = consumer_task
            self._state = _MemoryRevectorizationWakeWorkerState.RUNNING

    def submit_wake(self, *, job_id: str) -> MemoryRevectorizationWakeSubmissionResult:
        """Queue one exact Job ID without waiting for provider work."""

        exact_job_id = _require_job_id(job_id)
        if exact_job_id is None:
            return _submission_result(MemoryRevectorizationWakeSubmissionState.INPUT_INVALID)
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            return _submission_result(MemoryRevectorizationWakeSubmissionState.UNAVAILABLE)
        if (
            self._state is not _MemoryRevectorizationWakeWorkerState.RUNNING
            or self._owner_loop is not running_loop
        ):
            return _submission_result(MemoryRevectorizationWakeSubmissionState.UNAVAILABLE)
        try:
            self._queue.put_nowait(exact_job_id)
        except asyncio.QueueFull:
            return _submission_result(MemoryRevectorizationWakeSubmissionState.QUEUE_FULL)
        return _submission_result(MemoryRevectorizationWakeSubmissionState.ACCEPTED)

    async def stop(self) -> None:
        """Reject admission, discard pending notices, and settle in-flight work."""

        running_loop = asyncio.get_running_loop()
        async with self._lifecycle_lock:
            if self._owner_loop is not None and self._owner_loop is not running_loop:
                raise MemoryRevectorizationWakeWorkerUnavailable(_UNAVAILABLE_MESSAGE)
            if self._state is _MemoryRevectorizationWakeWorkerState.STOPPED:
                return
            if self._state is _MemoryRevectorizationWakeWorkerState.NEW:
                self._state = _MemoryRevectorizationWakeWorkerState.STOPPED
                return
            if self._state is _MemoryRevectorizationWakeWorkerState.FAILED:
                fatal = self._fatal_base_exception
                self._discard_pending_wakeups()
                self._consumer_task = None
                self._state = _MemoryRevectorizationWakeWorkerState.STOPPED
                if fatal is not None:
                    raise fatal
                return
            if self._state is not _MemoryRevectorizationWakeWorkerState.RUNNING:
                raise MemoryRevectorizationWakeWorkerUnavailable(_UNAVAILABLE_MESSAGE)

            self._state = _MemoryRevectorizationWakeWorkerState.STOPPING
            self._discard_pending_wakeups()
            consumer_task = self._consumer_task
            if consumer_task is None:
                self._state = _MemoryRevectorizationWakeWorkerState.STOPPED
                raise MemoryRevectorizationWakeWorkerUnavailable(_UNAVAILABLE_MESSAGE)

            self._queue.put_nowait(_STOP)
            shutdown_task = asyncio.create_task(
                self._stop_consumer(consumer_task),
                name="memory-revectorization-wake-shutdown",
            )
            try:
                await asyncio.shield(shutdown_task)
            except asyncio.CancelledError:
                await _settle_task(shutdown_task)
                self._consumer_task = None
                self._state = _MemoryRevectorizationWakeWorkerState.STOPPED
                raise
            except Exception:
                self._consumer_task = None
                self._state = _MemoryRevectorizationWakeWorkerState.STOPPED
                raise MemoryRevectorizationWakeWorkerUnavailable(_UNAVAILABLE_MESSAGE) from None
            except BaseException:
                self._consumer_task = None
                self._state = _MemoryRevectorizationWakeWorkerState.STOPPED
                raise

            self._consumer_task = None
            self._state = _MemoryRevectorizationWakeWorkerState.STOPPED

    async def _consume_wakeups(self) -> None:
        while True:
            item = await self._queue.get()
            try:
                if item is _STOP:
                    return
                if type(item) is not str:
                    continue
                try:
                    await _run_driver_wake(self._driver, job_id=item)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    # The durable Job remains the recovery source of truth. A
                    # failed process-local wake never invents terminal state.
                    continue
            finally:
                self._queue.task_done()

    async def _stop_consumer(self, consumer_task: asyncio.Task[None]) -> None:
        await consumer_task

    def _record_consumer_completion(self, consumer_task: asyncio.Task[None]) -> None:
        fatal: BaseException | None
        if consumer_task.cancelled():
            fatal = MemoryRevectorizationWakeWorkerUnavailable(_UNAVAILABLE_MESSAGE)
        else:
            try:
                fatal = consumer_task.exception()
            except BaseException as error:
                fatal = error
        if fatal is None:
            return
        self._fatal_base_exception = fatal
        if self._state is _MemoryRevectorizationWakeWorkerState.RUNNING:
            self._state = _MemoryRevectorizationWakeWorkerState.FAILED
        self._discard_pending_wakeups()

    def _discard_pending_wakeups(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            else:
                self._queue.task_done()


def _submission_result(
    state: MemoryRevectorizationWakeSubmissionState,
) -> MemoryRevectorizationWakeSubmissionResult:
    return MemoryRevectorizationWakeSubmissionResult(state=state)


async def _run_driver_wake(
    driver: _MemoryRevectorizationDriver,
    *,
    job_id: str,
) -> None:
    wake_task = asyncio.create_task(
        asyncio.to_thread(driver.wake_job, job_id=job_id),
        name="memory-revectorization-exact-wake",
    )
    try:
        await asyncio.shield(wake_task)
    except asyncio.CancelledError:
        await _settle_task(wake_task)
        raise


async def _settle_task(task: asyncio.Task[object]) -> None:
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
        except BaseException:
            break
    with suppress(BaseException):
        task.result()
