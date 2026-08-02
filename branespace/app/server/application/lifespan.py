from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from typing import Protocol

from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGateShutdownResult,
)

# Internal process-composition budget for settling operation custody before the
# mounted runtime tears down its exact provider supervisors.
COMPUTER_EXECUTION_SERVER_SHUTDOWN_TIMEOUT_SECONDS = 5.0


class _MountedRuntimeLifecycle(Protocol):
    async def start(self) -> object: ...

    async def stop(self) -> object: ...


class _MemoryWakeLifecycle(Protocol):
    async def start(self) -> object: ...

    async def stop(self) -> object: ...


class _ComputerExecutionShutdown(Protocol):
    def begin_shutdown(self) -> None: ...

    def finish_shutdown(
        self,
        *,
        timeout_seconds: float,
    ) -> ComputerExecutionProcessGateShutdownResult: ...


class _WebShellPresenterRegistryShutdown(Protocol):
    def close(self) -> None: ...


class AppServerLifespan:
    """Order one mounted generation's optional lanes and shutdown custody."""

    def __init__(
        self,
        *,
        mounted_runtime: _MountedRuntimeLifecycle,
        computer_executions: _ComputerExecutionShutdown,
        memory_wake_worker: _MemoryWakeLifecycle | None,
        web_shell_presenter_registry: _WebShellPresenterRegistryShutdown | None = None,
        computer_shutdown_timeout_seconds: float = (
            COMPUTER_EXECUTION_SERVER_SHUTDOWN_TIMEOUT_SECONDS
        ),
    ) -> None:
        if (
            type(computer_shutdown_timeout_seconds) is not float
            or not math.isfinite(computer_shutdown_timeout_seconds)
            or computer_shutdown_timeout_seconds < 0.0
        ):
            raise ValueError("computer execution server shutdown timeout is invalid.")
        self._mounted_runtime = mounted_runtime
        self._computer_executions = computer_executions
        self._memory_wake_worker = memory_wake_worker
        self._web_shell_presenter_registry = web_shell_presenter_registry
        self._computer_shutdown_timeout_seconds = computer_shutdown_timeout_seconds
        self._shutdown_completed = False

    async def start(self) -> None:
        if self._shutdown_completed:
            raise RuntimeError("mounted server generation is already stopped.")
        await self._mounted_runtime.start()
        if self._memory_wake_worker is None:
            return
        try:
            await self._memory_wake_worker.start()
        except BaseException:
            await self._rollback_start()
            raise

    async def stop(self) -> None:
        if self._shutdown_completed:
            return
        cancellation: asyncio.CancelledError | None = None
        first_error: BaseException | None = None

        if self._web_shell_presenter_registry is not None:
            try:
                self._web_shell_presenter_registry.close()
            except BaseException as error:
                first_error = _first_error(first_error, error)

        if self._memory_wake_worker is not None:
            try:
                _, step_cancellation = await _run_async_to_settlement(
                    self._memory_wake_worker.stop,
                    task_name="memory-revectorization-server-stop",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
            except BaseException as error:
                first_error = _first_error(first_error, error)

        try:
            self._computer_executions.begin_shutdown()
        except BaseException as error:
            first_error = _first_error(first_error, error)

        try:
            _, step_cancellation = await _run_sync_to_settlement(
                self._computer_executions.finish_shutdown,
                timeout_seconds=self._computer_shutdown_timeout_seconds,
                task_name="computer-execution-server-shutdown",
            )
            cancellation = _first_cancellation(cancellation, step_cancellation)
        except BaseException as error:
            first_error = _first_error(first_error, error)

        try:
            _, step_cancellation = await _run_async_to_settlement(
                self._mounted_runtime.stop,
                task_name="mounted-plugin-runtime-server-stop",
            )
            cancellation = _first_cancellation(cancellation, step_cancellation)
        except BaseException as error:
            first_error = _first_error(first_error, error)

        if first_error is None:
            self._shutdown_completed = True
        if cancellation is not None:
            raise cancellation
        if first_error is not None:
            raise first_error

    async def _rollback_start(self) -> None:
        cancellation: asyncio.CancelledError | None = None
        first_error: BaseException | None = None
        if self._web_shell_presenter_registry is not None:
            try:
                self._web_shell_presenter_registry.close()
            except BaseException as error:
                first_error = _first_error(first_error, error)
        try:
            self._computer_executions.begin_shutdown()
        except BaseException as error:
            first_error = _first_error(first_error, error)

        try:
            _, step_cancellation = await _run_sync_to_settlement(
                self._computer_executions.finish_shutdown,
                timeout_seconds=self._computer_shutdown_timeout_seconds,
                task_name="computer-execution-server-start-rollback",
            )
            cancellation = _first_cancellation(cancellation, step_cancellation)
        except BaseException as error:
            first_error = _first_error(first_error, error)

        try:
            _, step_cancellation = await _run_async_to_settlement(
                self._mounted_runtime.stop,
                task_name="mounted-plugin-runtime-start-rollback",
            )
            cancellation = _first_cancellation(cancellation, step_cancellation)
        except BaseException as error:
            first_error = _first_error(first_error, error)

        if first_error is None:
            self._shutdown_completed = True
        if cancellation is not None:
            raise cancellation
        if first_error is not None:
            raise first_error

    def __repr__(self) -> str:
        return "<Branespace server lifespan>"


async def _run_sync_to_settlement[**P, T](
    operation: Callable[P, T],
    /,
    *args: P.args,
    task_name: str,
    **kwargs: P.kwargs,
) -> tuple[T, asyncio.CancelledError | None]:
    task = asyncio.create_task(
        asyncio.to_thread(operation, *args, **kwargs),
        name=task_name,
    )
    return await _settle_task(task)


async def _run_async_to_settlement[T](
    operation: Callable[[], Awaitable[T]],
    *,
    task_name: str,
) -> tuple[T, asyncio.CancelledError | None]:
    task = asyncio.create_task(operation(), name=task_name)
    return await _settle_task(task)


async def _settle_task[T](
    task: asyncio.Task[T],
) -> tuple[T, asyncio.CancelledError | None]:
    cancellation: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as error:
            if cancellation is None:
                cancellation = error
            continue
        except BaseException:
            break

    try:
        result = task.result()
    except BaseException:
        if cancellation is not None:
            raise cancellation from None
        raise
    return result, cancellation


def _first_cancellation(
    current: asyncio.CancelledError | None,
    candidate: asyncio.CancelledError | None,
) -> asyncio.CancelledError | None:
    return current if current is not None else candidate


def _first_error(
    current: BaseException | None,
    candidate: BaseException,
) -> BaseException:
    return current if current is not None else candidate
