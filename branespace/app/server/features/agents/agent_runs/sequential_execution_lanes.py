from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import Executor, ThreadPoolExecutor
from functools import partial
from threading import Lock

SEQUENTIAL_HTTP_START_MAX_WORKERS = 4
SEQUENTIAL_HTTP_CONTROL_MAX_WORKERS = 2


class SequentialHttpServerExecutionLanes:
    """Bound one server generation's long starts away from control work."""

    __slots__ = (
        "_closed",
        "_control_executor",
        "_control_in_flight",
        "_control_max_workers",
        "_custody_shutdown_executor",
        "_admitting",
        "_start_executor",
        "_start_in_flight",
        "_start_max_workers",
        "_state_lock",
    )

    def __init__(
        self,
        *,
        start_max_workers: int = SEQUENTIAL_HTTP_START_MAX_WORKERS,
        control_max_workers: int = SEQUENTIAL_HTTP_CONTROL_MAX_WORKERS,
    ) -> None:
        if (
            type(start_max_workers) is not int
            or start_max_workers < 1
            or type(control_max_workers) is not int
            or control_max_workers < 1
        ):
            raise ValueError("sequential HTTP execution lanes are unavailable.")
        self._start_max_workers = start_max_workers
        self._start_executor = ThreadPoolExecutor(
            max_workers=start_max_workers,
            thread_name_prefix="branespace-sequential-http-start",
        )
        self._control_max_workers = control_max_workers
        self._control_executor = ThreadPoolExecutor(
            max_workers=control_max_workers,
            thread_name_prefix="branespace-sequential-http-control",
        )
        self._custody_shutdown_executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="branespace-sequential-http-shutdown",
        )
        self._state_lock = Lock()
        self._start_in_flight = 0
        self._control_in_flight = 0
        self._admitting = True
        self._closed = False

    @property
    def custody_shutdown_executor(self) -> Executor:
        return self._custody_shutdown_executor

    async def run_start[**P, T](
        self,
        operation: Callable[P, T],
        /,
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        """Immediately admit one bounded start or reject without queueing."""

        return await self._run_bounded(
            lane="start",
            executor=self._start_executor,
            operation=operation,
            args=args,
            kwargs=kwargs,
        )

    async def run_control[**P, T](
        self,
        operation: Callable[P, T],
        /,
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        """Immediately admit one bounded live control or reject without queueing."""

        return await self._run_bounded(
            lane="control",
            executor=self._control_executor,
            operation=operation,
            args=args,
            kwargs=kwargs,
        )

    def begin_shutdown(self) -> None:
        """Fence new starts and controls before custody settlement begins."""

        with self._state_lock:
            self._admitting = False

    async def _run_bounded[**P, T](
        self,
        *,
        lane: str,
        executor: Executor,
        operation: Callable[P, T],
        args: P.args,
        kwargs: P.kwargs,
    ) -> T:
        loop = asyncio.get_running_loop()
        with self._state_lock:
            if not self._claim_locked(lane):
                raise RuntimeError("sequential HTTP execution lane capacity is unavailable.")
            try:
                future = loop.run_in_executor(
                    executor,
                    partial(self._run_if_admitted, operation, args, kwargs),
                )
            except BaseException:
                self._release_locked(lane)
                raise
        future.add_done_callback(partial(self._release, lane))
        return await asyncio.shield(future)

    def _run_if_admitted[**P, T](
        self,
        operation: Callable[P, T],
        args: P.args,
        kwargs: P.kwargs,
    ) -> T:
        with self._state_lock:
            if not self._admitting or self._closed:
                raise RuntimeError("sequential HTTP execution lanes are closed.")
        return operation(*args, **kwargs)

    def close_after_custody_settlement(self) -> None:
        """Fence submissions and close both pools only after custody settled."""

        with self._state_lock:
            if self._closed:
                return
            self._admitting = False
            self._closed = True
        self._start_executor.shutdown(wait=True, cancel_futures=False)
        self._control_executor.shutdown(wait=True, cancel_futures=False)
        self._custody_shutdown_executor.shutdown(wait=True, cancel_futures=False)

    def _claim_locked(self, lane: str) -> bool:
        if not self._admitting or self._closed:
            return False
        if lane == "start":
            if self._start_in_flight >= self._start_max_workers:
                return False
            self._start_in_flight += 1
            return True
        if lane == "control":
            if self._control_in_flight >= self._control_max_workers:
                return False
            self._control_in_flight += 1
            return True
        raise RuntimeError("sequential HTTP execution lane is unavailable.")

    def _release(self, lane: str, _future: asyncio.Future[object]) -> None:
        with self._state_lock:
            self._release_locked(lane)

    def _release_locked(self, lane: str) -> None:
        if lane == "start" and self._start_in_flight > 0:
            self._start_in_flight -= 1
            return
        if lane == "control" and self._control_in_flight > 0:
            self._control_in_flight -= 1
            return
        raise RuntimeError("sequential HTTP execution lane accounting failed.")

    def __repr__(self) -> str:
        return "<SequentialHttpServerExecutionLanes bounded>"


__all__ = (
    "SEQUENTIAL_HTTP_CONTROL_MAX_WORKERS",
    "SEQUENTIAL_HTTP_START_MAX_WORKERS",
    "SequentialHttpServerExecutionLanes",
)
