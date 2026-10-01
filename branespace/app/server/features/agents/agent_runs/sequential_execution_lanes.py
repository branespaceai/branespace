from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from os import process_cpu_count
from threading import Event, Lock
from time import monotonic

SEQUENTIAL_HTTP_ADMISSION_TIMEOUT_SECONDS = 2.0
SEQUENTIAL_HTTP_QUERY_TIMEOUT_SECONDS = 2.0


@dataclass(eq=False, slots=True)
class _Admission:
    ready: Future[None] = field(default_factory=Future)
    admitted: bool = False


@dataclass(slots=True)
class _ExecutionLane:
    executor: ThreadPoolExecutor
    max_workers: int
    in_flight: int = 0
    waiters: dict[_Admission, None] = field(default_factory=dict)


class SequentialHttpServerExecutionLanes:
    """Hardware-sized starts, mutation controls and reads with isolated admission."""

    __slots__ = (
        "_closed",
        "_control",
        "_custody_shutdown_executor",
        "_admitting",
        "_query",
        "_start",
        "_state_lock",
    )

    def __init__(
        self,
        *,
        start_max_workers: int | None = None,
        control_max_workers: int | None = None,
    ) -> None:
        hardware_workers = process_cpu_count() or 1
        start_workers = hardware_workers if start_max_workers is None else start_max_workers
        control_workers = hardware_workers if control_max_workers is None else control_max_workers
        if any(type(count) is not int or count < 1 for count in (start_workers, control_workers)):
            raise ValueError("sequential HTTP execution lanes are unavailable.")
        self._start = _lane("start", start_workers)
        self._control = _lane("control", control_workers)
        self._query = _lane("query", hardware_workers)
        self._custody_shutdown_executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="branespace-sequential-http-shutdown",
        )
        self._state_lock = Lock()
        self._admitting = True
        self._closed = False

    @property
    def custody_shutdown_executor(self) -> Executor:
        return self._custody_shutdown_executor

    async def run_start[**P, T](
        self, operation: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs
    ) -> T:
        return await self._run(self._start, operation, args, kwargs, read_only=False)

    async def run_control[**P, T](
        self, operation: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs
    ) -> T:
        return await self._run(self._control, operation, args, kwargs, read_only=False)

    async def run_query[**P, T](
        self, operation: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs
    ) -> T:
        return await self._run(self._query, operation, args, kwargs, read_only=True)

    async def _run[**P, T](
        self,
        lane: _ExecutionLane,
        operation: Callable[P, T],
        args: P.args,
        kwargs: P.kwargs,
        *,
        read_only: bool,
    ) -> T:
        budget = (
            SEQUENTIAL_HTTP_QUERY_TIMEOUT_SECONDS
            if read_only
            else SEQUENTIAL_HTTP_ADMISSION_TIMEOUT_SECONDS
        )
        deadline = monotonic() + budget
        abandoned = Event() if read_only else None
        await self._admit(lane, deadline)
        try:
            with self._state_lock:
                if not self._admitting or self._closed:
                    raise RuntimeError("sequential HTTP execution lanes are closed.")
                if monotonic() >= deadline:
                    raise TimeoutError("sequential HTTP admission deadline expired.")
                future = lane.executor.submit(
                    self._run_if_admitted, operation, args, kwargs, abandoned, deadline
                )
        except BaseException:
            self._release(lane)
            raise
        # Actual completion owns capacity. A cancelled HTTP await cannot admit
        # replacement work while its callable still runs. Waiting requests never
        # enter the executor queue, so cancelled waiters leave no tombstones.
        future.add_done_callback(partial(self._release, lane))
        pending = asyncio.wrap_future(future)
        pending.add_done_callback(_observe_completion)
        try:
            if not read_only:
                # Admission is the only timeout for effects. Once dispatched,
                # preserve existing custody and never infer cancellation/retry.
                return await asyncio.shield(pending)
            done, _ = await asyncio.wait((pending,), timeout=max(0.0, deadline - monotonic()))
            if not done or monotonic() >= deadline:
                raise TimeoutError("sequential HTTP query deadline expired.")
            return pending.result()
        except asyncio.CancelledError, TimeoutError:
            if abandoned is not None:
                abandoned.set()
            raise

    async def _admit(self, lane: _ExecutionLane, deadline: float) -> None:
        admission = _Admission()
        with self._state_lock:
            if not self._admitting or self._closed:
                raise RuntimeError("sequential HTTP execution lane capacity is unavailable.")
            if lane.in_flight < lane.max_workers:
                lane.in_flight += 1
                return
            lane.waiters[admission] = None
        pending = asyncio.wrap_future(admission.ready)
        pending.add_done_callback(_observe_completion)
        try:
            done, _ = await asyncio.wait((pending,), timeout=max(0.0, deadline - monotonic()))
            if not done or monotonic() >= deadline:
                raise TimeoutError("sequential HTTP admission deadline expired.")
            pending.result()
        except BaseException:
            with self._state_lock:
                waiting = admission in lane.waiters
                lane.waiters.pop(admission, None)
                admitted = admission.admitted
            if admitted:
                self._release(lane)
            elif waiting:
                admission.ready.cancel()
            # A selected ticket belongs to the completion/shutdown notifier;
            # do not race that notifier by cancelling its future.
            raise

    def _release(self, lane: _ExecutionLane, _future: object = None) -> None:
        successor = None
        with self._state_lock:
            lane.in_flight -= 1
            if lane.in_flight < 0:
                raise RuntimeError("sequential HTTP execution lane accounting failed.")
            if self._admitting and not self._closed and lane.waiters:
                successor = next(iter(lane.waiters))
                lane.waiters.pop(successor)
                successor.admitted = True
                lane.in_flight += 1
        if successor is not None:
            successor.ready.set_result(None)

    def _run_if_admitted[**P, T](
        self,
        operation: Callable[P, T],
        args: P.args,
        kwargs: P.kwargs,
        abandoned: Event | None,
        deadline: float,
    ) -> T:
        with self._state_lock:
            if not self._admitting or self._closed:
                raise RuntimeError("sequential HTTP execution lanes are closed.")
        if abandoned is not None and (abandoned.is_set() or monotonic() >= deadline):
            raise RuntimeError("sequential HTTP query read was abandoned.")
        return operation(*args, **kwargs)

    def begin_shutdown(self) -> None:
        """Fence new requests and wake waiting admission before custody settlement."""
        with self._state_lock:
            waiting = self._fence_locked()
        _reject_waiting(waiting)

    def _fence_locked(self) -> tuple[_Admission, ...]:
        self._admitting = False
        waiting = []
        for lane in (self._start, self._control, self._query):
            waiting.extend(lane.waiters)
            lane.waiters.clear()
        return tuple(waiting)

    def close_after_custody_settlement(self) -> None:
        """Close all pools only after custody settled; retain running work until done."""
        with self._state_lock:
            if self._closed:
                return
            waiting = self._fence_locked()
            self._closed = True
        _reject_waiting(waiting)
        for lane in (self._start, self._control, self._query):
            lane.executor.shutdown(wait=True, cancel_futures=False)
        self._custody_shutdown_executor.shutdown(wait=True, cancel_futures=False)

    def __repr__(self) -> str:
        return "<SequentialHttpServerExecutionLanes hardware-sized>"


def _lane(name: str, workers: int) -> _ExecutionLane:
    return _ExecutionLane(
        executor=ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix=f"branespace-sequential-http-{name}"
        ),
        max_workers=workers,
    )


def _reject_waiting(waiting: tuple[_Admission, ...]) -> None:
    for admission in waiting:
        admission.ready.set_exception(RuntimeError("sequential HTTP execution lanes are closed."))


def _observe_completion(future: asyncio.Future[object]) -> None:
    if not future.cancelled():
        future.exception()


__all__ = ("SequentialHttpServerExecutionLanes",)
