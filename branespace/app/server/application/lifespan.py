from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from concurrent.futures import Executor, ThreadPoolExecutor
from contextlib import suppress
from functools import partial
from typing import Protocol

from branespace.app.runtime.computer.process import (
    COMPUTER_SUPERVISOR_SPAWN_CEILING_SECONDS,
    COMPUTER_SUPERVISOR_TERMINAL_CLEANUP_CEILING_SECONDS,
)
from branespace.app.runtime.computer.protocol import (
    COMPUTER_SUPERVISOR_HANDSHAKE_CEILING_SECONDS,
    COMPUTER_SUPERVISOR_PROVIDER_CLEANUP_GRACE_SECONDS,
    COMPUTER_SUPERVISOR_RESPONSE_IPC_MARGIN_SECONDS,
)
from branespace.app.server.features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpChallengeShutdownEvidence,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_MAX_DEADLINE_MILLISECONDS,
)

# Release-composition budget for settling direct operation custody before the
# mounted runtime tears down its exact provider supervisors. These are host
# protocol bounds, independent of any concrete resource-provider plugin.
COMPUTER_EXECUTION_SERVER_SETTLEMENT_GRACE_SECONDS = 5.0
COMPUTER_EXECUTION_SERVER_SHUTDOWN_TIMEOUT_SECONDS = (
    COMPUTER_SUPERVISOR_SPAWN_CEILING_SECONDS
    + COMPUTER_SUPERVISOR_HANDSHAKE_CEILING_SECONDS
    + COMPUTER_EXECUTION_MAX_DEADLINE_MILLISECONDS / 1_000
    + COMPUTER_SUPERVISOR_PROVIDER_CLEANUP_GRACE_SECONDS
    + COMPUTER_SUPERVISOR_RESPONSE_IPC_MARGIN_SECONDS
    + COMPUTER_SUPERVISOR_TERMINAL_CLEANUP_CEILING_SECONDS
    + COMPUTER_EXECUTION_SERVER_SETTLEMENT_GRACE_SECONDS
)

_SEQUENTIAL_HTTP_SHUTDOWN_INCOMPLETE = "sequential HTTP challenge custody shutdown is incomplete."
_COMPUTER_EXECUTION_SHUTDOWN_INCOMPLETE = "computer execution process-gate shutdown is incomplete."


class _MountedRuntimeLifecycle(Protocol):
    async def start(self) -> object: ...

    async def stop(self) -> object: ...


class _MemoryWakeLifecycle(Protocol):
    async def start(self) -> object: ...

    async def stop(self) -> object: ...


class _RelevanceMaintenanceLifecycle(Protocol):
    def start(self) -> object: ...

    def begin_shutdown(self) -> None: ...

    def stop(self) -> object: ...


class _AgentSessionLifecycle(Protocol):
    async def start(
        self,
        *,
        post_recovery_reconciliation: Callable[[], None] | None = None,
    ) -> object: ...

    async def stop(self) -> object: ...


class _ChannelHostLifecycle(Protocol):
    def start(self) -> object: ...

    def begin_shutdown(self) -> None: ...

    def stop(self) -> object: ...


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
        relevance_maintenance_worker: _RelevanceMaintenanceLifecycle | None = None,
        agent_session_worker: _AgentSessionLifecycle | None = None,
        channel_host_supervisor: _ChannelHostLifecycle | None = None,
        scheduler: _ChannelHostLifecycle | None = None,
        agent_work_polling=None,
        trusted_shell_launch_issuer: _WebShellPresenterRegistryShutdown | None = None,
        browser_binding_coordinator: _WebShellPresenterRegistryShutdown | None = None,
        web_shell_reattachment_registry: _WebShellPresenterRegistryShutdown | None = None,
        web_shell_presenter_registry: _WebShellPresenterRegistryShutdown | None = None,
        sequential_http_challenge_custody: (_SequentialHttpChallengeCustodyShutdown | None) = None,
        sequential_http_execution_lanes: SequentialHttpServerExecutionLanes | None = None,
        runtime_ready_reconciliation: Callable[[], None] | None = None,
        function_tool_presets_close: Callable[[], None] | None = None,
        function_tool_runs_close: Callable[[], None] | None = None,
        routing_close: Callable[[], None] | None = None,
        agent_debugger_close: Callable[[], None] | None = None,
        agent_debugger_prune: Callable[[], None] | None = None,
        oauth_setup_close: Callable[[], None] | None = None,
        managed_context_close: Callable[[], Awaitable[None]] | None = None,
        storage_close: Callable[[], None] | None = None,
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
        if sequential_http_execution_lanes is not None and (
            sequential_http_challenge_custody is None
            or type(sequential_http_execution_lanes) is not SequentialHttpServerExecutionLanes
        ):
            raise ValueError("sequential HTTP server execution lanes are unavailable.")
        self._mounted_runtime = mounted_runtime
        self._computer_executions = computer_executions
        self._computer_shutdown_executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="branespace-computer-shutdown",
        )
        self._memory_wake_worker = memory_wake_worker
        self._relevance_maintenance_worker = relevance_maintenance_worker
        self._agent_session_worker = agent_session_worker
        self._channel_hosts = channel_host_supervisor
        self._scheduler = scheduler
        self._agent_work_polling = agent_work_polling
        self._agent_work_polling_stopped = agent_work_polling is None
        self._scheduler_stopped = scheduler is None
        self._trusted_shell_launch_issuer = trusted_shell_launch_issuer
        self._browser_binding_coordinator = browser_binding_coordinator
        self._web_shell_reattachment_registry = web_shell_reattachment_registry
        self._web_shell_presenter_registry = web_shell_presenter_registry
        self._sequential_http_challenge_custody = sequential_http_challenge_custody
        self._sequential_http_execution_lanes = sequential_http_execution_lanes
        self._runtime_ready_reconciliation = runtime_ready_reconciliation
        self._function_tool_presets_close = function_tool_presets_close
        self._function_tool_runs_close = function_tool_runs_close
        self._routing_close = routing_close
        self._routing_closed = routing_close is None
        self._agent_debugger_close = agent_debugger_close
        self._agent_debugger_prune = agent_debugger_prune
        self._agent_debugger_expiry_handle: asyncio.TimerHandle | None = None
        self._oauth_setup_close = oauth_setup_close
        self._managed_context_close = managed_context_close
        self._managed_context_closed = managed_context_close is None
        self._storage_close = storage_close
        self._storage_closed = storage_close is None
        self._computer_shutdown_timeout_seconds = computer_shutdown_timeout_seconds

        self.update_preparation = None
        self._update_preparation_closed = False
        self._shutdown_started = False
        self._shutdown_completed = False
        self._function_tool_presets_closed = function_tool_presets_close is None
        self._function_tool_runs_closed = function_tool_runs_close is None
        self._agent_debugger_closed = agent_debugger_close is None
        self._oauth_setup_closed = oauth_setup_close is None
        self._sequential_admission_fenced = sequential_http_challenge_custody is None
        self._sequential_execution_admission_fenced = sequential_http_execution_lanes is None
        self._reattachment_registry_closed = web_shell_reattachment_registry is None
        self._presenter_registry_closed = web_shell_presenter_registry is None
        self._sequential_custody_settled = sequential_http_challenge_custody is None
        self._sequential_execution_lanes_closed = sequential_http_execution_lanes is None
        self._memory_wake_stopped = memory_wake_worker is None
        self._relevance_maintenance_admission_fenced = relevance_maintenance_worker is None
        self._relevance_maintenance_worker_stopped = relevance_maintenance_worker is None
        self._agent_session_worker_stopped = agent_session_worker is None
        self._channel_admission_fenced = channel_host_supervisor is None
        self._channel_hosts_stopped = channel_host_supervisor is None
        self._binding_coordinator_closed = browser_binding_coordinator is None
        self._trusted_launch_issuer_closed = trusted_shell_launch_issuer is None
        self._computer_admission_fenced = False
        self._computer_custody_settled = False
        self._computer_shutdown_executor_closed = False
        self._mounted_runtime_stopped = False

    async def start(self) -> None:
        if self._shutdown_started:
            raise RuntimeError("mounted server generation is already stopped.")
        try:
            await self._mounted_runtime.start()
            if self._runtime_ready_reconciliation is not None:
                await asyncio.to_thread(self._runtime_ready_reconciliation)
            if self._relevance_maintenance_worker is not None:
                await asyncio.to_thread(self._relevance_maintenance_worker.start)
            if self._agent_session_worker is not None:
                await self._agent_session_worker.start(
                    post_recovery_reconciliation=self._runtime_ready_reconciliation,
                )
            if self._channel_hosts is not None:
                await asyncio.to_thread(self._channel_hosts.start)
            if self._scheduler is not None:
                await asyncio.to_thread(self._scheduler.start)
            if self._agent_work_polling is not None:
                await asyncio.to_thread(self._agent_work_polling.start)
            if self._memory_wake_worker is not None:
                await self._memory_wake_worker.start()
            if self._agent_debugger_prune is not None:
                self._schedule_debugger_expiry()
            if self.update_preparation is not None:
                self.update_preparation.start()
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

    def begin_request_drain(self) -> None:
        """Fence new managed-generation work without cancelling retained custody."""
        self._shutdown_started = True
        self._fence_admission(request_custody_shutdown=False)

    def _schedule_debugger_expiry(self) -> None:
        self._agent_debugger_expiry_handle = asyncio.get_running_loop().call_later(
            1.0, self._prune_debugger_captures
        )

    def _prune_debugger_captures(self) -> None:
        if self._shutdown_started:
            return
        # Reads enforce exact expiry independently of idle-memory reclamation.
        with suppress(Exception):
            self._agent_debugger_prune()
        self._schedule_debugger_expiry()

    def _fence_admission(self, *, request_custody_shutdown: bool) -> None:
        admission_fence_error: BaseException | None = None
        if self.update_preparation is not None:
            self.update_preparation.begin_shutdown()
        if self._scheduler is not None:
            try:
                self._scheduler.begin_shutdown()
            except BaseException as error:
                admission_fence_error = error

        if not self._relevance_maintenance_admission_fenced:
            try:
                self._relevance_maintenance_worker.begin_shutdown()
            except BaseException as error:
                admission_fence_error = error
            else:
                self._relevance_maintenance_admission_fenced = True

        if not self._routing_closed:
            try:
                self._routing_close()
            except BaseException as error:
                admission_fence_error = error
            else:
                self._routing_closed = True

        if self._agent_debugger_expiry_handle is not None:
            self._agent_debugger_expiry_handle.cancel()
            self._agent_debugger_expiry_handle = None

        if not self._agent_debugger_closed:
            self._agent_debugger_close()
            self._agent_debugger_closed = True

        if not self._channel_admission_fenced:
            try:
                self._channel_hosts.begin_shutdown()
            except BaseException as error:
                admission_fence_error = error
            else:
                self._channel_admission_fenced = True

        if not self._sequential_execution_admission_fenced:
            try:
                lanes = self._sequential_http_execution_lanes
                if lanes is None:
                    raise RuntimeError(_SEQUENTIAL_HTTP_SHUTDOWN_INCOMPLETE)
                lanes.begin_shutdown()
            except BaseException as error:
                admission_fence_error = error
            else:
                self._sequential_execution_admission_fenced = True

        if (
            request_custody_shutdown
            and self._sequential_execution_admission_fenced
            and not self._sequential_admission_fenced
        ):
            try:
                custody = self._sequential_http_challenge_custody
                if custody is None:
                    raise RuntimeError(_SEQUENTIAL_HTTP_SHUTDOWN_INCOMPLETE)
                # Unlike the execution-lane fence, this requests destructive
                # owner settlement and remains after HTTP request draining.
                custody.begin_shutdown()
            except BaseException as error:
                admission_fence_error = error
            else:
                self._sequential_admission_fenced = True

        if not self._computer_admission_fenced:
            try:
                self._computer_executions.begin_shutdown()
            except BaseException as error:
                if admission_fence_error is None:
                    admission_fence_error = error
            else:
                self._computer_admission_fenced = True

        if admission_fence_error is not None:
            _raise_stage_error(error=admission_fence_error, cancellation=None)

    async def _stop_to_settlement(self, *, task_context: str) -> None:
        cancellation: asyncio.CancelledError | None = None
        self._fence_admission(request_custody_shutdown=True)

        if not self._agent_work_polling_stopped:
            _, step_cancellation = await _run_sync_to_settlement(
                self._agent_work_polling.stop,
                task_name=f"agent-polling-{task_context}",
            )
            cancellation = _first_cancellation(cancellation, step_cancellation)
            self._agent_work_polling_stopped = True

        if self.update_preparation is not None and not self._update_preparation_closed:
            _, step_cancellation = await _run_async_to_settlement(
                self.update_preparation.close, task_name=f"update-preparation-{task_context}"
            )
            cancellation = _first_cancellation(cancellation, step_cancellation)
            self._update_preparation_closed = True

        if not self._scheduler_stopped:
            try:
                _, step_cancellation = await _run_sync_to_settlement(
                    self._scheduler.stop,
                    task_name=f"scheduler-{task_context}",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._scheduler_stopped = True

        if not self._channel_hosts_stopped:
            try:
                _, step_cancellation = await _run_sync_to_settlement(
                    self._channel_hosts.stop,
                    task_name=f"channel-hosts-{task_context}",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._channel_hosts_stopped = True

        if not self._managed_context_closed:
            try:
                _, step_cancellation = await _run_async_to_settlement(
                    self._managed_context_close,
                    task_name=f"managed-context-{task_context}",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._managed_context_closed = True

        if not self._oauth_setup_closed:
            try:
                await asyncio.to_thread(self._oauth_setup_close)
            except Exception:
                raise RuntimeError("OAuth setup shutdown is unavailable.") from None
            self._oauth_setup_closed = True

        if not self._function_tool_runs_closed:
            try:
                await asyncio.to_thread(self._function_tool_runs_close)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._function_tool_runs_closed = True

        if not self._function_tool_presets_closed:
            try:
                self._function_tool_presets_close()
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._function_tool_presets_closed = True

        if not self._binding_coordinator_closed:
            try:
                coordinator = self._browser_binding_coordinator
                if coordinator is None:
                    raise RuntimeError("browser-binding coordinator shutdown is unavailable.")
                coordinator.close()
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._binding_coordinator_closed = True

        if not self._trusted_launch_issuer_closed:
            try:
                issuer = self._trusted_shell_launch_issuer
                if issuer is None:
                    raise RuntimeError("trusted Shell launch issuer shutdown is unavailable.")
                issuer.close()
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._trusted_launch_issuer_closed = True

        if not self._reattachment_registry_closed:
            try:
                registry = self._web_shell_reattachment_registry
                if registry is None:
                    raise RuntimeError(_SEQUENTIAL_HTTP_SHUTDOWN_INCOMPLETE)
                registry.close()
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._reattachment_registry_closed = True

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
                    executor=(
                        self._sequential_http_execution_lanes.custody_shutdown_executor
                        if self._sequential_http_execution_lanes is not None
                        else None
                    ),
                    task_name=f"sequential-http-custody-{task_context}",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
                _require_complete_sequential_shutdown(evidence)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._sequential_custody_settled = True

        if not self._sequential_execution_lanes_closed:
            try:
                lanes = self._sequential_http_execution_lanes
                if lanes is None or not self._sequential_custody_settled:
                    raise RuntimeError(_SEQUENTIAL_HTTP_SHUTDOWN_INCOMPLETE)
                lanes.close_after_custody_settlement()
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._sequential_execution_lanes_closed = True

        if not self._relevance_maintenance_worker_stopped:
            try:
                worker = self._relevance_maintenance_worker
                if worker is None:
                    raise RuntimeError("relevance maintenance worker shutdown is unavailable.")
                _, step_cancellation = await _run_sync_to_settlement(
                    worker.stop,
                    task_name=f"relevance-maintenance-{task_context}",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._relevance_maintenance_worker_stopped = True

        if not self._agent_session_worker_stopped:
            try:
                worker = self._agent_session_worker
                if worker is None:
                    raise RuntimeError("agent session worker shutdown is unavailable.")
                _, step_cancellation = await _run_async_to_settlement(
                    worker.stop,
                    task_name=f"agent-session-worker-{task_context}",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._agent_session_worker_stopped = True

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

        if not self._computer_custody_settled:
            try:
                result, step_cancellation = await _run_sync_to_settlement(
                    self._computer_executions.finish_shutdown,
                    timeout_seconds=self._computer_shutdown_timeout_seconds,
                    executor=self._computer_shutdown_executor,
                    task_name=f"computer-execution-{task_context}",
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
                _require_complete_computer_shutdown(result)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._computer_custody_settled = True

        if not self._computer_shutdown_executor_closed:
            try:
                if not self._computer_custody_settled:
                    raise RuntimeError(_COMPUTER_EXECUTION_SHUTDOWN_INCOMPLETE)
                self._computer_shutdown_executor.shutdown(
                    wait=True,
                    cancel_futures=False,
                )
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._computer_shutdown_executor_closed = True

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

        if not self._storage_closed:
            try:
                _, step_cancellation = await _run_sync_to_settlement(
                    self._storage_close, task_name=f"selected-storage-{task_context}"
                )
                cancellation = _first_cancellation(cancellation, step_cancellation)
            except BaseException as error:
                _raise_stage_error(error=error, cancellation=cancellation)
            self._storage_closed = True

        self._shutdown_completed = True
        if cancellation is not None:
            raise cancellation

    def __repr__(self) -> str:
        return "<Branespace server lifespan>"


async def _run_sync_to_settlement[**P, T](
    operation: Callable[P, T],
    /,
    *args: P.args,
    executor: Executor | None = None,
    task_name: str,
    **kwargs: P.kwargs,
) -> tuple[T, asyncio.CancelledError | None]:
    async def invoke() -> T:
        if executor is None:
            return await asyncio.to_thread(operation, *args, **kwargs)
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(executor, partial(operation, *args, **kwargs))

    task = asyncio.create_task(invoke(), name=task_name)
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
