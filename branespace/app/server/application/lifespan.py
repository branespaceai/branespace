from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from typing import Protocol

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    SequentialHttpChallengeShutdownEvidence,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)

# Internal process-composition budget for settling operation custody before the
# mounted runtime tears down its exact provider supervisors.
COMPUTER_EXECUTION_SERVER_SHUTDOWN_TIMEOUT_SECONDS = 5.0

_SEQUENTIAL_HTTP_SHUTDOWN_INCOMPLETE = "sequential HTTP challenge custody shutdown is incomplete."
_COMPUTER_EXECUTION_SHUTDOWN_INCOMPLETE = "computer execution process-gate shutdown is incomplete."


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


class _SequentialHttpChallengeCustodyShutdown(Protocol):
    def begin_shutdown(self) -> None: ...

    def finish_shutdown(self) -> SequentialHttpChallengeShutdownEvidence: ...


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
        sequential_http_challenge_custody: (_SequentialHttpChallengeCustodyShutdown | None) = None,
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
        self._sequential_http_challenge_custody = sequential_http_challenge_custody
        self._computer_shutdown_timeout_seconds = computer_shutdown_timeout_seconds

        self._shutdown_started = False
        self._shutdown_completed = False
        self._sequential_admission_fenced = sequential_http_challenge_custody is None
        self._presenter_registry_closed = web_shell_presenter_registry is None
        self._sequential_custody_settled = sequential_http_challenge_custody is None
        self._memory_wake_stopped = memory_wake_worker is None
        self._computer_admission_fenced = False
        self._computer_custody_settled = False
        self._mounted_runtime_stopped = False

    async def start(self) -> None:
        if self._shutdown_started:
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
        self._shutdown_started = True
        await self._stop_to_settlement(task_context="server-shutdown")

    async def _rollback_start(self) -> None:
        self._shutdown_started = True
        await self._stop_to_settlement(task_context="server-start-rollback")

    async def _stop_to_settlement(self, *, task_context: str) -> None:
        cancellation: asyncio.CancelledError | None = None

        if not self._sequential_admission_fenced:
            try:
                custody = self._sequential_http_challenge_custody
                if custody is None:
                    raise RuntimeError(_SEQUENTIAL_HTTP_SHUTDOWN_INCOMPLETE)
                custody.begin_shutdown()
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._sequential_admission_fenced = True

        if not self._presenter_registry_closed:
            try:
                registry = self._web_shell_presenter_registry
                if registry is None:
                    raise RuntimeError(_SEQUENTIAL_HTTP_SHUTDOWN_INCOMPLETE)
                registry.close()
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._presenter_registry_closed = True

        if not self._sequential_custody_settled:
            try:
                custody = self._sequential_http_challenge_custody
                if custody is None:
                    raise RuntimeError(_SEQUENTIAL_HTTP_SHUTDOWN_INCOMPLETE)
                evidence, step_cancellation = await _run_sync_to_settlement(
                    custody.finish_shutdown,
                    task_name=f"sequential-http-custody-{task_context}",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
                _require_complete_sequential_shutdown(evidence)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._sequential_custody_settled = True

        if not self._memory_wake_stopped:
            try:
                wake_worker = self._memory_wake_worker
                if wake_worker is None:
                    raise RuntimeError("memory wake-worker shutdown is unavailable.")
                _, step_cancellation = await _run_async_to_settlement(
                    wake_worker.stop,
                    task_name=f"memory-revectorization-{task_context}",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._memory_wake_stopped = True

        if not self._computer_admission_fenced:
            try:
                self._computer_executions.begin_shutdown()
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._computer_admission_fenced = True

        if not self._computer_custody_settled:
            try:
                result, step_cancellation = await _run_sync_to_settlement(
                    self._computer_executions.finish_shutdown,
                    timeout_seconds=self._computer_shutdown_timeout_seconds,
                    task_name=f"computer-execution-{task_context}",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
                _require_complete_computer_shutdown(result)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._computer_custody_settled = True

        if not self._mounted_runtime_stopped:
            try:
                _, step_cancellation = await _run_async_to_settlement(
                    self._mounted_runtime.stop,
                    task_name=f"mounted-plugin-runtime-{task_context}",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._mounted_runtime_stopped = True

        self._shutdown_completed = True
        if cancellation is not None:
            raise cancellation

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


def _require_complete_sequential_shutdown(
    evidence: SequentialHttpChallengeShutdownEvidence,
) -> None:
    if (
        type(evidence) is not SequentialHttpChallengeShutdownEvidence
        or evidence.complete is not True
    ):
        raise RuntimeError(_SEQUENTIAL_HTTP_SHUTDOWN_INCOMPLETE)


def _require_complete_computer_shutdown(
    result: ComputerExecutionProcessGateShutdownResult,
) -> None:
    if (
        type(result) is not ComputerExecutionProcessGateShutdownResult
        or result.state is not ComputerExecutionProcessGateShutdownState.COMPLETE
    ):
        raise RuntimeError(_COMPUTER_EXECUTION_SHUTDOWN_INCOMPLETE)


def _raise_stage_error(
    *,
    error: BaseException,
    cancellation: asyncio.CancelledError | None,
) -> None:
    if cancellation is not None:
        raise cancellation from None
    raise error
