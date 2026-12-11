from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.computer.process import (
    COMPUTER_SUPERVISOR_SPAWN_CEILING_SECONDS,
    COMPUTER_SUPERVISOR_TERMINAL_CLEANUP_CEILING_SECONDS,
)
from branespace.app.runtime.computer.protocol import (
    COMPUTER_SUPERVISOR_HANDSHAKE_CEILING_SECONDS,
    COMPUTER_SUPERVISOR_PROVIDER_CLEANUP_GRACE_SECONDS,
    COMPUTER_SUPERVISOR_RESPONSE_IPC_MARGIN_SECONDS,
)
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.lifespan import (
    COMPUTER_EXECUTION_SERVER_SETTLEMENT_GRACE_SECONDS,
    COMPUTER_EXECUTION_SERVER_SHUTDOWN_TIMEOUT_SECONDS,
    AppServerLifespan,
)
from branespace.app.server.application.main import create_server_app
from branespace.app.server.features.computer_executions.composition import (
    AppComputerExecutionEndpoint,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpChallengeShutdownEvidence,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGateError,
    ComputerExecutionProcessGateErrorCode,
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
    PhysicalResourceGateAcquireState,
    PhysicalResourceGateOperationHandoff,
)
from branespace.app.services.computer_executions.direct.dtos import (
    PrepareSupervisedComputerCommandResult,
    PrepareSupervisedComputerCommandState,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionDirectResult,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
    ComputerExecutionDirectResultState,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_MAX_DEADLINE_MILLISECONDS,
)
from branespace.surfaces.http.features.computer_executions.contracts import (
    ComputerExecutionPreparationState,
)
from tests.support.computer.supervision.gates import _PHYSICAL_LOCK_A, _operation_id
from tests.support.computer.surfaces.http import _prepare_result

_AUTHORITY_SCOPE = "bearer:computer-execution-server-fixture"
_IDEMPOTENCY_KEY = "computer-execution-server-request"
_PREPARE_REQUEST = {
    "schema_id": "computer.execute.prepare_request.direct_supervised.v1",
    "resource_reference": "00000000-0000-4000-8000-000000000001",
    "request": {},
}


class ServerComputerExecutionAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_endpoint_constructs_one_service_with_caller_owned_gate_and_catalog(
        self,
    ) -> None:
        catalog = object()
        replacement_catalog = object()
        storage_provider = object()
        runtime = _MountedRuntime(catalog=catalog)
        gates = ComputerExecutionProcessGates()
        service = _CommandService()

        with patch(
            "branespace.app.server.features.computer_executions.composition."
            "DirectSupervisedComputerExecutionService",
            return_value=service,
        ) as service_factory:
            endpoint = AppComputerExecutionEndpoint(
                app_home=Path("/tmp/brane-server-computer-fixture"),
                storage_provider=storage_provider,  # type: ignore[arg-type]
                mounted_runtime=runtime,  # type: ignore[arg-type]
                process_gates=gates,
            )

        service_factory.assert_called_once()
        call_kwargs = service_factory.call_args.kwargs
        self.assertEqual(
            set(call_kwargs),
            {"app_home", "storage_provider", "catalog_source", "process_gates"},
        )
        self.assertEqual(call_kwargs["app_home"], endpoint._app_home)
        self.assertIs(call_kwargs["storage_provider"], storage_provider)
        self.assertIs(call_kwargs["process_gates"], gates)
        self.assertTrue(callable(call_kwargs["catalog_source"]))
        self.assertIs(call_kwargs["catalog_source"](), catalog)
        self.assertIs(endpoint._catalog, catalog)
        runtime.computer_resources = replacement_catalog
        self.assertIs(call_kwargs["catalog_source"](), replacement_catalog)
        self.assertIs(endpoint._catalog, replacement_catalog)
        self.assertIs(endpoint._process_gates, gates)
        self.assertIs(endpoint._service, service)
        self.assertNotIn("/tmp", repr(endpoint))

    async def test_endpoint_rejects_non_exact_process_gates_before_service_composition(
        self,
    ) -> None:
        class _DerivedProcessGates(ComputerExecutionProcessGates):
            pass

        runtime = _MountedRuntime(catalog=object())
        invalid_values = (object(), _DerivedProcessGates())
        with patch(
            "branespace.app.server.features.computer_executions.composition."
            "DirectSupervisedComputerExecutionService"
        ) as service_factory:
            for value in invalid_values:
                with (
                    self.subTest(value_type=type(value).__name__),
                    self.assertRaisesRegex(TypeError, "exact computer execution process gates"),
                ):
                    AppComputerExecutionEndpoint(
                        app_home=Path("/tmp/brane-server-computer-fixture"),
                        storage_provider=object(),  # type: ignore[arg-type]
                        mounted_runtime=runtime,  # type: ignore[arg-type]
                        process_gates=value,  # type: ignore[arg-type]
                    )

        service_factory.assert_not_called()

    async def test_endpoint_shutdown_terminalizes_the_exact_caller_owned_gate(self) -> None:
        gates = ComputerExecutionProcessGates()
        endpoint = AppComputerExecutionEndpoint(
            app_home=Path("/tmp/brane-server-computer-fixture"),
            storage_provider=object(),  # type: ignore[arg-type]
            mounted_runtime=_MountedRuntime(catalog=object()),  # type: ignore[arg-type]
            process_gates=gates,
        )

        endpoint.begin_shutdown()
        shutdown = endpoint.finish_shutdown(timeout_seconds=0.0)

        self.assertIs(shutdown.state, ComputerExecutionProcessGateShutdownState.COMPLETE)
        self.assertIs(gates.finish_shutdown(timeout_seconds=0.0), shutdown)

    async def test_prepare_uses_fixed_http_origin_off_loop(self) -> None:
        service = _CommandService()
        endpoint = _endpoint(service)

        outcome = await endpoint.prepare(
            authority_scope=_AUTHORITY_SCOPE,
            prepare_request_payload=_PREPARE_REQUEST,
        )

        self.assertIs(
            outcome.state,
            ComputerExecutionPreparationState.COMMAND_DENIED,
        )
        self.assertIsNone(outcome.prepare_result)
        self.assertEqual(service.prepare_calls, 1)
        self.assertNotEqual(service.prepare_thread_id, threading.get_ident())
        assert service.prepare_command is not None
        self.assertEqual(service.prepare_command.command_origin, "local.http")
        self.assertEqual(service.prepare_command.authority_scope, _AUTHORITY_SCOPE)

    async def test_invalid_prepare_envelope_is_denied_without_service_work(self) -> None:
        service = _CommandService()
        endpoint = _endpoint(service)

        outcome = await endpoint.prepare(
            authority_scope=_AUTHORITY_SCOPE,
            prepare_request_payload={
                **_PREPARE_REQUEST,
                "approved": True,
            },
        )

        self.assertIs(
            outcome.state,
            ComputerExecutionPreparationState.COMMAND_DENIED,
        )
        self.assertIsNone(outcome.prepare_result)
        self.assertEqual(service.prepare_calls, 0)

    async def test_prepared_result_is_exactly_revalidated_before_return(self) -> None:
        prepare_result = _prepare_result()
        service = _PreparedCommandService(prepare_result)
        endpoint = _endpoint(service)

        outcome = await endpoint.prepare(
            authority_scope=_AUTHORITY_SCOPE,
            prepare_request_payload=_PREPARE_REQUEST,
        )

        self.assertIs(outcome.state, ComputerExecutionPreparationState.PREPARED)
        self.assertEqual(outcome.prepare_result, prepare_result)
        self.assertIsNot(outcome.prepare_result, prepare_result)
        self.assertEqual(service.prepare_calls, 1)

    async def test_execute_uses_fixed_http_origin_and_settles_once_when_cancelled(
        self,
    ) -> None:
        service = _BlockingCommandService()
        endpoint = _endpoint(service)
        self.addCleanup(service.release.set)

        request_task = asyncio.create_task(
            endpoint.execute_supervised(
                authority_scope=_AUTHORITY_SCOPE,
                idempotency_key=_IDEMPOTENCY_KEY,
                packet_payload={},
            )
        )
        await _wait_for_thread_event(service.entered)

        request_task.cancel()
        await asyncio.sleep(0)

        self.assertFalse(request_task.done())
        self.assertEqual(service.execute_calls, 1)
        service.release.set()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(request_task, timeout=2)

        self.assertTrue(service.finished.is_set())
        self.assertEqual(service.execute_calls, 1)
        assert service.execute_command is not None
        self.assertEqual(service.execute_command.command_origin, "local.http")
        self.assertEqual(service.execute_command.authority_scope, _AUTHORITY_SCOPE)
        self.assertEqual(service.execute_command.idempotency_key, _IDEMPOTENCY_KEY)

    async def test_prepare_settles_once_when_cancelled(self) -> None:
        service = _BlockingPrepareService()
        endpoint = _endpoint(service)
        self.addCleanup(service.release.set)

        request_task = asyncio.create_task(
            endpoint.prepare(
                authority_scope=_AUTHORITY_SCOPE,
                prepare_request_payload=_PREPARE_REQUEST,
            )
        )
        await _wait_for_thread_event(service.entered)

        request_task.cancel()
        await asyncio.sleep(0)

        self.assertFalse(request_task.done())
        self.assertEqual(service.prepare_calls, 1)
        service.release.set()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(request_task, timeout=2)

        self.assertTrue(service.finished.is_set())
        self.assertEqual(service.prepare_calls, 1)

    async def test_list_and_inspect_share_generation_catalog_and_home(self) -> None:
        service = _CommandService()
        endpoint = _endpoint(service)
        calls: list[tuple[str, object, object, object]] = []

        def list_query(
            *,
            home: Path,
            storage_provider: object,
            catalog: object,
        ) -> tuple[()]:
            calls.append(("list", home, storage_provider, catalog))
            return ()

        def inspect_query(
            *,
            home: Path,
            storage_provider: object,
            operation_id: str,
        ) -> None:
            calls.append(("inspect", home, storage_provider, operation_id))
            return None

        with (
            patch(
                "branespace.app.server.features.computer_executions.composition.list_mounted_computer_resources",
                side_effect=list_query,
            ),
            patch(
                "branespace.app.server.features.computer_executions.composition.inspect_computer_execution_operation",
                side_effect=inspect_query,
            ),
        ):
            resources = await endpoint.list_resources()
            inspection = await endpoint.inspect(operation_id="00000000-0000-4000-8000-000000000001")

        self.assertEqual(resources, ())
        self.assertIsNone(inspection)
        self.assertEqual(
            calls,
            [
                (
                    "list",
                    Path("/tmp/brane-server-computer-fixture"),
                    endpoint._storage_provider,
                    endpoint._catalog,
                ),
                (
                    "inspect",
                    Path("/tmp/brane-server-computer-fixture"),
                    endpoint._storage_provider,
                    "00000000-0000-4000-8000-000000000001",
                ),
            ],
        )

    async def test_list_rejects_more_than_generation_resource_bound(self) -> None:
        endpoint = _endpoint(_CommandService())
        with (
            patch(
                "branespace.app.server.features.computer_executions.composition.list_mounted_computer_resources",
                return_value=tuple(object() for _ in range(257)),
            ),
            self.assertRaisesRegex(
                RuntimeError,
                "computer resource inspection is unavailable",
            ),
        ):
            await endpoint.list_resources()

    async def test_server_composition_shares_endpoint_with_lifespan_and_catalog(
        self,
    ) -> None:
        process_gates = ComputerExecutionProcessGates()
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            with patch(
                "branespace.app.server.application.main.ComputerExecutionProcessGates",
                return_value=process_gates,
            ) as process_gates_factory:
                app = create_server_app(app_home=app_home)

        endpoint = app.state.services.computer_execution_endpoint
        lifespan = app.state.services.lifespan_startup_service
        process_gates_factory.assert_called_once_with()
        self.assertIsInstance(endpoint, AppComputerExecutionEndpoint)
        self.assertIsInstance(lifespan, AppServerLifespan)
        self.assertIs(lifespan._computer_executions, endpoint)
        self.assertIs(endpoint._catalog, app.state.plugin_runtime.computer_resources)
        self.assertIs(endpoint._process_gates, process_gates)


class ServerComputerExecutionLifespanTests(unittest.IsolatedAsyncioTestCase):
    async def test_release_shutdown_budget_is_derived_from_supervisor_protocol(self) -> None:
        self.assertEqual(
            COMPUTER_EXECUTION_SERVER_SHUTDOWN_TIMEOUT_SECONDS,
            COMPUTER_SUPERVISOR_SPAWN_CEILING_SECONDS
            + COMPUTER_SUPERVISOR_HANDSHAKE_CEILING_SECONDS
            + COMPUTER_EXECUTION_MAX_DEADLINE_MILLISECONDS / 1_000
            + COMPUTER_SUPERVISOR_PROVIDER_CLEANUP_GRACE_SECONDS
            + COMPUTER_SUPERVISOR_RESPONSE_IPC_MARGIN_SECONDS
            + COMPUTER_SUPERVISOR_TERMINAL_CLEANUP_CEILING_SECONDS
            + COMPUTER_EXECUTION_SERVER_SETTLEMENT_GRACE_SECONDS,
        )
        self.assertEqual(COMPUTER_EXECUTION_SERVER_SHUTDOWN_TIMEOUT_SECONDS, 200.25)

    async def test_direct_request_paused_before_physical_gate_is_fenced_before_drain(
        self,
    ) -> None:
        events: list[str] = []
        process_gates = ComputerExecutionProcessGates()
        computer = _ProcessGateLifecycleComputerExecution(events, process_gates)
        sequential_custody = _BlockingLifecycleSequentialHttpCustody(events)
        accepted = threading.Event()
        release_request = threading.Event()
        request_done = threading.Event()
        outcomes: list[object] = []
        t1_writes: list[str] = []
        provider_dispatches: list[str] = []

        def accepted_request() -> None:
            handoff = PhysicalResourceGateOperationHandoff()
            accepted.set()
            release_request.wait()
            try:
                result = process_gates.try_acquire_physical_resource(
                    physical_resource_lock_id=_PHYSICAL_LOCK_A,
                    operation_id=_operation_id(),
                    handoff=handoff,
                )
                outcomes.append(result)
                if result.state is PhysicalResourceGateAcquireState.ACQUIRED:
                    handoff.claim()
                    t1_writes.append("T1")
                    provider_dispatches.append("dispatch")
                    handoff.close_proven_pre_t1()
            except BaseException as error:
                outcomes.append(error)
            finally:
                request_done.set()

        request_thread = threading.Thread(target=accepted_request, daemon=True)
        request_thread.start()
        self.assertTrue(accepted.wait(1.0))
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=None,
            computer_executions=computer,
            sequential_http_challenge_custody=sequential_custody,
        )
        self.addCleanup(sequential_custody.release.set)
        self.addCleanup(release_request.set)

        await lifespan.start()
        stop_task = asyncio.create_task(lifespan.stop())
        await _wait_for_thread_event(sequential_custody.entered)
        self.assertEqual(
            events[:4],
            [
                "runtime.start",
                "sequential.begin_shutdown",
                "computer.begin_shutdown",
                "sequential.finish_shutdown",
            ],
        )

        release_request.set()
        await _wait_for_thread_event(request_done)
        request_thread.join(timeout=1.0)
        self.assertEqual(len(outcomes), 1)
        self.assertIsInstance(outcomes[0], ComputerExecutionProcessGateError)
        assert isinstance(outcomes[0], ComputerExecutionProcessGateError)
        self.assertIs(outcomes[0].code, ComputerExecutionProcessGateErrorCode.SHUTTING_DOWN)
        self.assertEqual(t1_writes, [])
        self.assertEqual(provider_dispatches, [])

        sequential_custody.release.set()
        await asyncio.wait_for(stop_task, timeout=2.0)
        self.assertEqual(events[-2:], ["computer.finish_shutdown", "runtime.stop"])

    async def test_lifespan_orders_runtime_wake_and_computer_shutdown(self) -> None:
        events: list[str] = []
        runtime = _LifecycleRuntime(events)
        wake_worker = _LifecycleWakeWorker(events)
        computer = _LifecycleComputerExecution(events)
        lifespan = AppServerLifespan(
            mounted_runtime=runtime,
            memory_wake_worker=wake_worker,
            computer_executions=computer,
        )

        await lifespan.start()
        await lifespan.stop()

        self.assertEqual(
            events,
            [
                "runtime.start",
                "wake.start",
                "computer.begin_shutdown",
                "wake.stop",
                "computer.finish_shutdown",
                "runtime.stop",
            ],
        )
        with self.assertRaisesRegex(RuntimeError, "already stopped"):
            await lifespan.start()
        self.assertEqual(
            computer.finish_timeouts,
            [COMPUTER_EXECUTION_SERVER_SHUTDOWN_TIMEOUT_SECONDS],
        )
        self.assertNotEqual(computer.finish_thread_id, threading.get_ident())
        self.assertNotIn("/tmp", repr(lifespan))

    async def test_lifespan_without_memory_still_fences_before_runtime_stop(self) -> None:
        events: list[str] = []
        runtime = _LifecycleRuntime(events)
        computer = _LifecycleComputerExecution(events)
        lifespan = AppServerLifespan(
            mounted_runtime=runtime,
            memory_wake_worker=None,
            computer_executions=computer,
        )

        await lifespan.start()
        await lifespan.stop()

        self.assertEqual(
            events,
            [
                "runtime.start",
                "computer.begin_shutdown",
                "computer.finish_shutdown",
                "runtime.stop",
            ],
        )

    async def test_lifespan_closes_presenter_generation_before_other_shutdown(
        self,
    ) -> None:
        events: list[str] = []
        runtime = _LifecycleRuntime(events)
        wake_worker = _LifecycleWakeWorker(events)
        computer = _LifecycleComputerExecution(events)
        sequential_custody = _LifecycleSequentialHttpCustody(events)
        presenter_registry = _LifecyclePresenterRegistry(events)
        lifespan = AppServerLifespan(
            mounted_runtime=runtime,
            memory_wake_worker=wake_worker,
            computer_executions=computer,
            web_shell_presenter_registry=presenter_registry,
            sequential_http_challenge_custody=sequential_custody,
        )

        await lifespan.start()
        await lifespan.stop()
        await lifespan.stop()

        self.assertEqual(
            events,
            [
                "runtime.start",
                "wake.start",
                "sequential.begin_shutdown",
                "computer.begin_shutdown",
                "presenter.close",
                "sequential.finish_shutdown",
                "wake.stop",
                "computer.finish_shutdown",
                "runtime.stop",
            ],
        )
        self.assertEqual(presenter_registry.close_count, 1)

    async def test_cancelled_stop_settles_bounded_computer_shutdown_before_runtime(
        self,
    ) -> None:
        events: list[str] = []
        runtime = _LifecycleRuntime(events)
        computer = _BlockingLifecycleComputerExecution(events)
        lifespan = AppServerLifespan(
            mounted_runtime=runtime,
            memory_wake_worker=None,
            computer_executions=computer,
            computer_shutdown_timeout_seconds=0.25,
        )
        self.addCleanup(computer.release.set)

        await lifespan.start()
        stop_task = asyncio.create_task(lifespan.stop())
        await _wait_for_thread_event(computer.entered)

        stop_task.cancel()
        await asyncio.sleep(0)

        self.assertFalse(stop_task.done())
        self.assertNotIn("runtime.stop", events)
        computer.release.set()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(stop_task, timeout=2)

        self.assertEqual(
            events,
            [
                "runtime.start",
                "computer.begin_shutdown",
                "computer.finish_shutdown",
                "runtime.stop",
            ],
        )
        self.assertEqual(computer.finish_timeouts, [0.25])
        self.assertTrue(computer.finished.is_set())

    async def test_wake_start_failure_rolls_back_computer_before_runtime(self) -> None:
        events: list[str] = []
        runtime = _LifecycleRuntime(events)
        wake_worker = _FailingLifecycleWakeWorker(events)
        computer = _LifecycleComputerExecution(events)
        sequential_custody = _LifecycleSequentialHttpCustody(events)
        presenter_registry = _LifecyclePresenterRegistry(events)
        lifespan = AppServerLifespan(
            mounted_runtime=runtime,
            memory_wake_worker=wake_worker,
            computer_executions=computer,
            web_shell_presenter_registry=presenter_registry,
            sequential_http_challenge_custody=sequential_custody,
        )

        with self.assertRaisesRegex(RuntimeError, "wake unavailable"):
            await lifespan.start()

        self.assertEqual(
            events,
            [
                "runtime.start",
                "wake.start",
                "sequential.begin_shutdown",
                "computer.begin_shutdown",
                "presenter.close",
                "sequential.finish_shutdown",
                "wake.stop",
                "computer.finish_shutdown",
                "runtime.stop",
            ],
        )

    async def test_cancelled_start_rollback_settles_before_runtime_stop(self) -> None:
        events: list[str] = []
        runtime = _LifecycleRuntime(events)
        wake_worker = _FailingLifecycleWakeWorker(events)
        computer = _BlockingLifecycleComputerExecution(events)
        lifespan = AppServerLifespan(
            mounted_runtime=runtime,
            memory_wake_worker=wake_worker,
            computer_executions=computer,
            computer_shutdown_timeout_seconds=0.25,
        )
        self.addCleanup(computer.release.set)

        start_task = asyncio.create_task(lifespan.start())
        await _wait_for_thread_event(computer.entered)
        start_task.cancel()
        start_task.cancel()
        await asyncio.sleep(0)

        self.assertFalse(start_task.done())
        self.assertNotIn("runtime.stop", events)
        computer.release.set()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(start_task, timeout=2)

        self.assertEqual(
            events,
            [
                "runtime.start",
                "wake.start",
                "computer.begin_shutdown",
                "wake.stop",
                "computer.finish_shutdown",
                "runtime.stop",
            ],
        )
        self.assertTrue(computer.finished.is_set())

        await lifespan.stop()
        self.assertEqual(events.count("computer.finish_shutdown"), 1)
        self.assertEqual(events.count("runtime.stop"), 1)


def _endpoint(service: object) -> AppComputerExecutionEndpoint:
    endpoint = object.__new__(AppComputerExecutionEndpoint)
    endpoint._app_home = Path("/tmp/brane-server-computer-fixture")
    endpoint._storage_provider = object()
    endpoint._catalog = object()
    endpoint._process_gates = object()
    endpoint._service = service
    return endpoint


def _command_denied_preparation() -> PrepareSupervisedComputerCommandResult:
    return PrepareSupervisedComputerCommandResult(
        state=PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        prepare_result=None,
    )


def _command_denied_execution() -> ComputerExecutionDirectResult:
    return ComputerExecutionDirectResult(
        schema_id=COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
        state=ComputerExecutionDirectResultState.COMMAND_DENIED,
        challenge_id=None,
        operation_id=None,
        reason_code="invalid_command",
        resource_quarantined=False,
        duplicate_state=None,
        provider_response=None,
    )


class _MountedRuntime:
    def __init__(self, *, catalog: object) -> None:
        self.computer_resources = catalog


class _CommandService:
    def __init__(self) -> None:
        self.prepare_calls = 0
        self.prepare_command = None
        self.prepare_thread_id: int | None = None
        self.execute_calls = 0
        self.execute_command = None

    def prepare_supervised(self, command: object) -> PrepareSupervisedComputerCommandResult:
        self.prepare_calls += 1
        self.prepare_command = command
        self.prepare_thread_id = threading.get_ident()
        return _command_denied_preparation()

    def execute_supervised(self, command: object) -> ComputerExecutionDirectResult:
        self.execute_calls += 1
        self.execute_command = command
        return _command_denied_execution()


class _BlockingCommandService(_CommandService):
    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()

    def execute_supervised(self, command: object) -> ComputerExecutionDirectResult:
        self.execute_calls += 1
        self.execute_command = command
        self.entered.set()
        self.release.wait(timeout=2)
        self.finished.set()
        return _command_denied_execution()


class _PreparedCommandService(_CommandService):
    def __init__(self, prepare_result: object) -> None:
        super().__init__()
        self.prepare_result = prepare_result

    def prepare_supervised(self, command: object) -> PrepareSupervisedComputerCommandResult:
        self.prepare_calls += 1
        self.prepare_command = command
        return PrepareSupervisedComputerCommandResult(
            state=PrepareSupervisedComputerCommandState.PREPARED,
            prepare_result=self.prepare_result,
        )


class _BlockingPrepareService(_CommandService):
    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()

    def prepare_supervised(self, command: object) -> PrepareSupervisedComputerCommandResult:
        self.prepare_calls += 1
        self.prepare_command = command
        self.entered.set()
        self.release.wait(timeout=2)
        self.finished.set()
        return _command_denied_preparation()


class _LifecycleRuntime:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    async def start(self) -> None:
        self.events.append("runtime.start")

    async def stop(self) -> None:
        self.events.append("runtime.stop")


class _LifecycleWakeWorker:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    async def start(self) -> None:
        self.events.append("wake.start")

    async def stop(self) -> None:
        self.events.append("wake.stop")


class _FailingLifecycleWakeWorker(_LifecycleWakeWorker):
    async def start(self) -> None:
        self.events.append("wake.start")
        raise RuntimeError("wake unavailable")


class _LifecycleComputerExecution:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.finish_timeouts: list[float] = []
        self.finish_thread_id: int | None = None

    def begin_shutdown(self) -> None:
        self.events.append("computer.begin_shutdown")

    def finish_shutdown(
        self,
        *,
        timeout_seconds: float,
    ) -> ComputerExecutionProcessGateShutdownResult:
        self.events.append("computer.finish_shutdown")
        self.finish_timeouts.append(timeout_seconds)
        self.finish_thread_id = threading.get_ident()
        return _complete_computer_shutdown_result()


class _LifecyclePresenterRegistry:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.close_count = 0

    def close(self) -> None:
        self.events.append("presenter.close")
        self.close_count += 1


class _LifecycleSequentialHttpCustody:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def begin_shutdown(self) -> None:
        self.events.append("sequential.begin_shutdown")

    def finish_shutdown(self) -> SequentialHttpChallengeShutdownEvidence:
        self.events.append("sequential.finish_shutdown")
        return _complete_sequential_shutdown_evidence()


class _BlockingLifecycleSequentialHttpCustody(_LifecycleSequentialHttpCustody):
    def __init__(self, events: list[str]) -> None:
        super().__init__(events)
        self.entered = threading.Event()
        self.release = threading.Event()

    def finish_shutdown(self) -> SequentialHttpChallengeShutdownEvidence:
        self.events.append("sequential.finish_shutdown")
        self.entered.set()
        self.release.wait(timeout=2)
        return _complete_sequential_shutdown_evidence()


class _ProcessGateLifecycleComputerExecution:
    def __init__(
        self,
        events: list[str],
        process_gates: ComputerExecutionProcessGates,
    ) -> None:
        self.events = events
        self.process_gates = process_gates

    def begin_shutdown(self) -> None:
        self.events.append("computer.begin_shutdown")
        self.process_gates.begin_shutdown()

    def finish_shutdown(
        self,
        *,
        timeout_seconds: float,
    ) -> ComputerExecutionProcessGateShutdownResult:
        self.events.append("computer.finish_shutdown")
        return self.process_gates.finish_shutdown(timeout_seconds=timeout_seconds)


class _BlockingLifecycleComputerExecution(_LifecycleComputerExecution):
    def __init__(self, events: list[str]) -> None:
        super().__init__(events)
        self.entered = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()

    def finish_shutdown(
        self,
        *,
        timeout_seconds: float,
    ) -> ComputerExecutionProcessGateShutdownResult:
        self.events.append("computer.finish_shutdown")
        self.finish_timeouts.append(timeout_seconds)
        self.entered.set()
        self.release.wait(timeout=2)
        self.finished.set()
        return _complete_computer_shutdown_result()


def _complete_sequential_shutdown_evidence() -> SequentialHttpChallengeShutdownEvidence:
    return SequentialHttpChallengeShutdownEvidence(
        admission_fenced=True,
        owner_lanes_observed=0,
        owner_threads_closed=0,
        destructive_settlement_failures=0,
    )


def _complete_computer_shutdown_result() -> ComputerExecutionProcessGateShutdownResult:
    return ComputerExecutionProcessGateShutdownResult(
        state=ComputerExecutionProcessGateShutdownState.COMPLETE,
        active_http_leases=0,
        active_physical_leases=0,
        newly_quarantined_physical_resources=0,
    )


async def _wait_for_thread_event(event: threading.Event) -> None:
    for _ in range(200):
        if event.is_set():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("thread call did not begin")


if __name__ == "__main__":
    unittest.main()
