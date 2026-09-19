from __future__ import annotations

import asyncio
import json
import multiprocessing
import os
import signal
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from branespace.app.server.application.lifespan import AppServerLifespan
from branespace.app.server.application.main import (
    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
    run_server,
)
from branespace.app.server.features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS,
    SEQUENTIAL_HTTP_OWNER_CLEANUP_GRACE_SECONDS,
    SEQUENTIAL_HTTP_ROLE_EFFECT_TIMEOUT_CEILING_SECONDS,
    SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_EMBEDDING_TIMEOUT_CEILING_SECONDS,
    SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_INFERENCE_TIMEOUT_CEILING_SECONDS,
    SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_TIMEOUT_CEILING_SECONDS,
    SequentialHttpChallengeOwnerShutdownError,
    SequentialHttpChallengeShutdownEvidence,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpChallengeStartError,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeToken,
    new_sequential_run_challenge_packet,
    parse_sequential_run_prepare_request,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.agents.runs.sequential.http.test_challenge_custody import (
    _Behavior,
    _initial_command,
    _manager,
    _preparation,
    _safe_close,
    _start_preflight_and_reservation,
)
from tests.support.computer.resources.descriptors import _descriptor
from tests.support.http.fakes import StaticStatusService

_SCALED_STALLED_PROVIDER_SECONDS = SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS + 0.75


class ServerLifespanFailClosedShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_runtime_ready_reconciliation_precedes_background_workers(self) -> None:
        events: list[str] = []
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=_LifecycleWakeWorker(events),
            computer_executions=_LifecycleComputerExecution(events),
            runtime_ready_reconciliation=lambda: events.append("runtime.reconcile"),
        )

        await lifespan.start()
        await lifespan.stop()

        self.assertEqual(
            events[:3],
            ["runtime.start", "runtime.reconcile", "wake.start"],
        )

    async def test_runtime_reconciles_recovered_turn_fences_before_dispatch(self) -> None:
        events: list[str] = []
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=None,
            agent_session_worker=_RecoveringAgentSessionWorker(events),
            computer_executions=_LifecycleComputerExecution(events),
            runtime_ready_reconciliation=lambda: events.append("runtime.reconcile"),
        )

        await lifespan.start()
        await lifespan.stop()

        self.assertEqual(
            events[:5],
            [
                "runtime.start",
                "runtime.reconcile",
                "agent.recover",
                "runtime.reconcile",
                "agent.dispatch",
            ],
        )

    async def test_relevance_maintenance_is_runtime_bound_and_stops_before_teardown(
        self,
    ) -> None:
        events: list[str] = []
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=_LifecycleWakeWorker(events),
            relevance_maintenance_worker=_LifecycleRelevanceMaintenanceWorker(events),
            computer_executions=_LifecycleComputerExecution(events),
            runtime_ready_reconciliation=lambda: events.append("runtime.reconcile"),
        )

        await lifespan.start()
        await lifespan.stop()

        self.assertEqual(
            events,
            [
                "runtime.start",
                "runtime.reconcile",
                "relevance.start",
                "wake.start",
                "computer.begin_shutdown",
                "relevance.stop",
                "wake.stop",
                "computer.finish_shutdown",
                "runtime.stop",
            ],
        )

    async def test_incomplete_sequential_settlement_blocks_lower_teardown_and_retries(
        self,
    ) -> None:
        events: list[str] = []
        sequential_custody = _RetryableSequentialHttpCustody(events)
        presenter_registry = _LifecyclePresenterRegistry(events)
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=_LifecycleWakeWorker(events),
            computer_executions=_LifecycleComputerExecution(events),
            web_shell_presenter_registry=presenter_registry,
            sequential_http_challenge_custody=sequential_custody,
        )

        await lifespan.start()
        with self.assertRaisesRegex(
            RuntimeError,
            "sequential HTTP challenge custody shutdown is incomplete",
        ):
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
            ],
        )
        sequential_custody.complete = True

        await lifespan.stop()

        self.assertEqual(events.count("sequential.begin_shutdown"), 1)
        self.assertEqual(events.count("presenter.close"), 1)
        self.assertEqual(events.count("sequential.finish_shutdown"), 2)
        self.assertEqual(events.count("wake.stop"), 1)
        self.assertEqual(
            events[-4:],
            [
                "sequential.finish_shutdown",
                "wake.stop",
                "computer.finish_shutdown",
                "runtime.stop",
            ],
        )

    async def test_forged_sequential_settlement_evidence_blocks_lower_teardown(
        self,
    ) -> None:
        events: list[str] = []
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=None,
            computer_executions=_LifecycleComputerExecution(events),
            sequential_http_challenge_custody=_ForgedSequentialHttpCustody(events),
        )

        await lifespan.start()
        with self.assertRaisesRegex(
            RuntimeError,
            "sequential HTTP challenge custody shutdown is incomplete",
        ):
            await lifespan.stop()

        self.assertEqual(
            events,
            [
                "runtime.start",
                "sequential.begin_shutdown",
                "computer.begin_shutdown",
                "sequential.finish_shutdown",
            ],
        )

    async def test_raised_sequential_settlement_failure_blocks_lower_teardown(
        self,
    ) -> None:
        events: list[str] = []
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=_LifecycleWakeWorker(events),
            computer_executions=_LifecycleComputerExecution(events),
            sequential_http_challenge_custody=_RaisingSequentialHttpCustody(events),
        )

        await lifespan.start()
        with self.assertRaises(SequentialHttpChallengeOwnerShutdownError):
            await lifespan.stop()

        self.assertEqual(
            events,
            [
                "runtime.start",
                "wake.start",
                "sequential.begin_shutdown",
                "computer.begin_shutdown",
                "sequential.finish_shutdown",
            ],
        )

    async def test_cancelled_stop_settles_stubborn_sequential_owner_before_lower_teardown(
        self,
    ) -> None:
        events: list[str] = []
        sequential_custody = _BlockingSequentialHttpCustody(events)
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=None,
            computer_executions=_LifecycleComputerExecution(events),
            sequential_http_challenge_custody=sequential_custody,
        )
        self.addCleanup(sequential_custody.release.set)

        await lifespan.start()
        stop_task = asyncio.create_task(lifespan.stop())
        await _wait_for_thread_event(sequential_custody.entered)

        stop_task.cancel()
        await asyncio.sleep(0)

        self.assertFalse(stop_task.done())
        self.assertIn("computer.begin_shutdown", events)
        self.assertNotIn("runtime.stop", events)
        sequential_custody.release.set()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(stop_task, timeout=2)

        self.assertEqual(
            events,
            [
                "runtime.start",
                "sequential.begin_shutdown",
                "computer.begin_shutdown",
                "sequential.finish_shutdown",
                "computer.finish_shutdown",
                "runtime.stop",
            ],
        )
        self.assertTrue(sequential_custody.finished.is_set())

    async def test_incomplete_shared_gate_shutdown_blocks_runtime_stop_and_retries(
        self,
    ) -> None:
        events: list[str] = []
        computer = _RetryableLifecycleComputerExecution(events)
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=_LifecycleWakeWorker(events),
            computer_executions=computer,
        )

        await lifespan.start()
        with self.assertRaisesRegex(
            RuntimeError,
            "computer execution process-gate shutdown is incomplete",
        ):
            await lifespan.stop()

        self.assertEqual(
            events,
            [
                "runtime.start",
                "wake.start",
                "computer.begin_shutdown",
                "wake.stop",
                "computer.finish_shutdown",
            ],
        )
        computer.complete = True

        await lifespan.stop()

        self.assertEqual(events.count("wake.stop"), 1)
        self.assertEqual(events.count("computer.begin_shutdown"), 1)
        self.assertEqual(events.count("computer.finish_shutdown"), 2)
        self.assertEqual(events[-2:], ["computer.finish_shutdown", "runtime.stop"])

    async def test_forged_complete_gate_result_does_not_authorize_runtime_stop(
        self,
    ) -> None:
        events: list[str] = []
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=None,
            computer_executions=_ForgedLifecycleComputerExecution(events),
        )

        await lifespan.start()
        with self.assertRaisesRegex(
            RuntimeError,
            "computer execution process-gate shutdown is incomplete",
        ):
            await lifespan.stop()

        self.assertEqual(
            events,
            [
                "runtime.start",
                "computer.begin_shutdown",
                "computer.finish_shutdown",
            ],
        )

    async def test_raised_shared_gate_shutdown_blocks_runtime_stop_and_retries(
        self,
    ) -> None:
        events: list[str] = []
        computer = _RetryableRaisingLifecycleComputerExecution(events)
        lifespan = AppServerLifespan(
            mounted_runtime=_LifecycleRuntime(events),
            memory_wake_worker=_LifecycleWakeWorker(events),
            computer_executions=computer,
        )

        await lifespan.start()
        with self.assertRaisesRegex(RuntimeError, "fixture gate shutdown failed"):
            await lifespan.stop()

        self.assertNotIn("runtime.stop", events)
        computer.raise_on_finish = False

        await lifespan.stop()

        self.assertEqual(events.count("wake.stop"), 1)
        self.assertEqual(events.count("computer.begin_shutdown"), 1)
        self.assertEqual(events.count("computer.finish_shutdown"), 2)
        self.assertEqual(events[-2:], ["computer.finish_shutdown", "runtime.stop"])


class SequentialHttpShutdownBudgetTests(unittest.TestCase):
    def test_release_shutdown_budget_has_closed_internal_arithmetic_and_cleanup(
        self,
    ) -> None:
        self.assertEqual(
            SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_INFERENCE_TIMEOUT_CEILING_SECONDS,
            210.0,
        )
        self.assertEqual(
            SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_EMBEDDING_TIMEOUT_CEILING_SECONDS,
            160.0,
        )
        self.assertEqual(SEQUENTIAL_HTTP_ROLE_EFFECT_TIMEOUT_CEILING_SECONDS, 210.0)
        self.assertEqual(
            SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_TIMEOUT_CEILING_SECONDS,
            SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_INFERENCE_TIMEOUT_CEILING_SECONDS
            + SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_EMBEDDING_TIMEOUT_CEILING_SECONDS,
        )
        self.assertEqual(SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_TIMEOUT_CEILING_SECONDS, 370.0)
        self.assertEqual(SEQUENTIAL_HTTP_OWNER_CLEANUP_GRACE_SECONDS, 30.0)
        self.assertEqual(
            SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS,
            SEQUENTIAL_HTTP_ROLE_EFFECT_TIMEOUT_CEILING_SECONDS
            + SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_TIMEOUT_CEILING_SECONDS
            + SEQUENTIAL_HTTP_OWNER_CLEANUP_GRACE_SECONDS,
        )
        self.assertEqual(SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS, 610.0)
        self.assertGreater(
            SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS,
            SEQUENTIAL_HTTP_ROLE_EFFECT_TIMEOUT_CEILING_SECONDS,
        )

        manager = _manager(
            _Behavior(_preparation(web=True)),
            shutdown_wait_seconds=SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS,
        )
        self.assertTrue(manager.close().complete)

        with self.assertRaisesRegex(ValueError, "shutdown_wait_seconds"):
            _manager(
                _Behavior(_preparation(web=True)),
                shutdown_wait_seconds=(SEQUENTIAL_HTTP_CHALLENGE_SHUTDOWN_WAIT_SECONDS + 0.001),
            )

    def test_shutdown_waits_for_stalled_provider_deadline_without_hard_cancellation(
        self,
    ) -> None:
        provider_stall_seconds = 0.12
        shutdown_wait_seconds = 0.30
        preparation = _preparation(web=True)
        behavior = _Behavior(
            preparation,
            block_start=True,
            ignore_host_shutdown=True,
        )
        manager = _manager(
            behavior,
            shutdown_wait_seconds=shutdown_wait_seconds,
        )
        self.addCleanup(_safe_close, manager)
        self.addCleanup(behavior.finish_start.set)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)
        manager.decide_initial_approval(
            challenge_id=result.challenge_packet.challenge_id,
            command=_initial_command(result),
        )
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="stalled-provider-start",
        )

        with ThreadPoolExecutor(max_workers=1) as pool:
            start = pool.submit(
                manager.start_run,
                preflight=preflight,
                reservation=reservation,
            )
            self.assertTrue(behavior.start_entered.wait(1.0))
            manager.begin_shutdown()
            provider_deadline = threading.Timer(
                provider_stall_seconds,
                behavior.finish_start.set,
            )
            provider_deadline.start()
            settlement_started = time.monotonic()
            try:
                evidence = manager.finish_shutdown()
            finally:
                provider_deadline.cancel()
                provider_deadline.join(timeout=1.0)
            elapsed = time.monotonic() - settlement_started

            with self.assertRaises(SequentialHttpChallengeStartError):
                start.result(timeout=1.0)

        self.assertTrue(evidence.complete)
        self.assertGreaterEqual(elapsed, provider_stall_seconds * 0.75)
        self.assertLess(elapsed, shutdown_wait_seconds)
        self.assertGreater(behavior.host_shutdown_count, 0)


class ServerProcessSignalShutdownTests(unittest.TestCase):
    def test_one_sigterm_reaches_lifespan_with_blocking_shielded_start(self) -> None:
        context = multiprocessing.get_context("spawn")
        port = _reserve_loopback_port()
        request_finished = threading.Event()
        request_outcomes: list[tuple[int | None, str | None, object | None]] = []
        observed_events: list[str] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            event_path = Path(tmpdir) / "server-lifecycle-events"
            process = context.Process(
                target=_serve_stalled_provider_fixture,
                args=(port, tmpdir, str(event_path)),
            )
            process.start()
            request_thread: threading.Thread | None = None
            signal_sent = False
            try:
                _wait_for_http_ready(port=port, process=process)

                def issue_blocking_start() -> None:
                    request = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/v1/agent-runs/sequential",
                        data=json.dumps(_signal_start_payload()).encode("utf-8"),
                        headers={
                            "Authorization": "Bearer local-secret",
                            "Content-Type": "application/json",
                            "Idempotency-Key": "signal-shutdown-start-key",
                        },
                        method="POST",
                    )
                    try:
                        with urllib.request.urlopen(request, timeout=8.0) as response:
                            response.read()
                        request_outcomes.append(
                            (response.status, response.headers.get("Cache-Control"), None)
                        )
                    except urllib.error.HTTPError as error:
                        try:
                            request_outcomes.append(
                                (
                                    error.code,
                                    error.headers.get("Cache-Control"),
                                    json.loads(error.read().decode("utf-8")),
                                )
                            )
                        finally:
                            error.close()
                    except OSError, urllib.error.URLError:
                        request_outcomes.append((None, None, None))
                    finally:
                        request_finished.set()

                request_thread = threading.Thread(
                    target=issue_blocking_start,
                    name="test-blocking-sequential-http-request",
                    daemon=True,
                )
                request_thread.start()
                _wait_for_process_event(
                    event_path=event_path,
                    process=process,
                    expected="start.enter",
                    observed=observed_events,
                )

                signal_started = time.monotonic()
                os.kill(process.pid, signal.SIGTERM)
                signal_sent = True
                process.join(timeout=6.0)
                signal_elapsed = time.monotonic() - signal_started

                self.assertFalse(process.is_alive(), observed_events)
                # Uvicorn deliberately restores and re-raises the initiating
                # signal after its graceful lifecycle has fully completed.
                self.assertEqual(process.exitcode, -signal.SIGTERM, observed_events)
                self.assertTrue(request_finished.wait(timeout=2.0))
                observed_events[:] = _read_process_events(event_path)

                expected_order = (
                    "runtime.start",
                    "start.enter",
                    "sequential.begin_shutdown",
                    "computer.begin_shutdown",
                    "sequential.finish_shutdown.enter",
                    "provider.timeout",
                    "start.exit",
                    "sequential.finish_shutdown.exit",
                    "computer.finish_shutdown",
                    "runtime.stop",
                    "lifespan.stop.complete",
                )
                positions = [observed_events.index(event) for event in expected_order]
                self.assertEqual(positions, sorted(positions), observed_events)
                self.assertEqual(
                    request_outcomes,
                    [
                        (
                            503,
                            "no-store",
                            {"detail": "Sequential agent Run endpoint is unavailable."},
                        )
                    ],
                )
                self.assertLess(
                    signal_elapsed,
                    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS + 4.0,
                )
                self.assertGreaterEqual(
                    signal_elapsed,
                    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
                )
            finally:
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=2.0)
                if process.is_alive():
                    process.kill()
                    process.join(timeout=2.0)
                if request_thread is not None:
                    request_thread.join(timeout=2.0)

            self.assertTrue(signal_sent)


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


class _LifecycleRelevanceMaintenanceWorker:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def start(self) -> None:
        self.events.append("relevance.start")

    def stop(self) -> None:
        self.events.append("relevance.stop")


class _RecoveringAgentSessionWorker:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    async def start(
        self,
        *,
        post_recovery_reconciliation: Callable[[], None] | None = None,
    ) -> None:
        self.events.append("agent.recover")
        if post_recovery_reconciliation is not None:
            post_recovery_reconciliation()
        self.events.append("agent.dispatch")

    async def stop(self) -> None:
        self.events.append("agent.stop")


class _LifecycleComputerExecution:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def begin_shutdown(self) -> None:
        self.events.append("computer.begin_shutdown")

    def finish_shutdown(
        self,
        *,
        timeout_seconds: float,
    ) -> ComputerExecutionProcessGateShutdownResult:
        del timeout_seconds
        self.events.append("computer.finish_shutdown")
        return _complete_computer_shutdown_result()


class _RetryableLifecycleComputerExecution(_LifecycleComputerExecution):
    def __init__(self, events: list[str]) -> None:
        super().__init__(events)
        self.complete = False

    def finish_shutdown(
        self,
        *,
        timeout_seconds: float,
    ) -> ComputerExecutionProcessGateShutdownResult:
        del timeout_seconds
        self.events.append("computer.finish_shutdown")
        if self.complete:
            return _complete_computer_shutdown_result()
        return ComputerExecutionProcessGateShutdownResult(
            state=ComputerExecutionProcessGateShutdownState.INCOMPLETE,
            active_http_leases=1,
            active_physical_leases=0,
            newly_quarantined_physical_resources=0,
        )


class _ForgedCompleteGateResult:
    state = ComputerExecutionProcessGateShutdownState.COMPLETE


class _ForgedLifecycleComputerExecution(_LifecycleComputerExecution):
    def finish_shutdown(self, *, timeout_seconds: float) -> object:
        del timeout_seconds
        self.events.append("computer.finish_shutdown")
        return _ForgedCompleteGateResult()


class _RetryableRaisingLifecycleComputerExecution(_LifecycleComputerExecution):
    def __init__(self, events: list[str]) -> None:
        super().__init__(events)
        self.raise_on_finish = True

    def finish_shutdown(
        self,
        *,
        timeout_seconds: float,
    ) -> ComputerExecutionProcessGateShutdownResult:
        del timeout_seconds
        self.events.append("computer.finish_shutdown")
        if self.raise_on_finish:
            raise RuntimeError("fixture gate shutdown failed")
        return _complete_computer_shutdown_result()


class _LifecyclePresenterRegistry:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def close(self) -> None:
        self.events.append("presenter.close")


class _LifecycleSequentialHttpCustody:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def begin_shutdown(self) -> None:
        self.events.append("sequential.begin_shutdown")


class _RetryableSequentialHttpCustody(_LifecycleSequentialHttpCustody):
    def __init__(self, events: list[str]) -> None:
        super().__init__(events)
        self.complete = False

    def finish_shutdown(self) -> SequentialHttpChallengeShutdownEvidence:
        self.events.append("sequential.finish_shutdown")
        return SequentialHttpChallengeShutdownEvidence(
            admission_fenced=True,
            owner_lanes_observed=1,
            owner_threads_closed=1 if self.complete else 0,
            destructive_settlement_failures=0,
        )


class _ForgedSequentialShutdownEvidence:
    complete = True


class _ForgedSequentialHttpCustody(_LifecycleSequentialHttpCustody):
    def finish_shutdown(self) -> object:
        self.events.append("sequential.finish_shutdown")
        return _ForgedSequentialShutdownEvidence()


class _RaisingSequentialHttpCustody(_LifecycleSequentialHttpCustody):
    def finish_shutdown(self) -> SequentialHttpChallengeShutdownEvidence:
        self.events.append("sequential.finish_shutdown")
        raise SequentialHttpChallengeOwnerShutdownError(
            SequentialHttpChallengeShutdownEvidence(
                admission_fenced=True,
                owner_lanes_observed=1,
                owner_threads_closed=0,
                destructive_settlement_failures=0,
            )
        )


class _BlockingSequentialHttpCustody(_LifecycleSequentialHttpCustody):
    def __init__(self, events: list[str]) -> None:
        super().__init__(events)
        self.entered = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()

    def finish_shutdown(self) -> SequentialHttpChallengeShutdownEvidence:
        self.events.append("sequential.finish_shutdown")
        self.entered.set()
        self.release.wait(timeout=2)
        self.finished.set()
        return SequentialHttpChallengeShutdownEvidence(
            admission_fenced=True,
            owner_lanes_observed=1,
            owner_threads_closed=1,
            destructive_settlement_failures=0,
        )


def _complete_computer_shutdown_result() -> ComputerExecutionProcessGateShutdownResult:
    return ComputerExecutionProcessGateShutdownResult(
        state=ComputerExecutionProcessGateShutdownState.COMPLETE,
        active_http_leases=0,
        active_physical_leases=0,
        newly_quarantined_physical_resources=0,
    )


def _serve_stalled_provider_fixture(
    port: int,
    app_home: str,
    event_path: str,
) -> None:
    lanes = SequentialHttpServerExecutionLanes(
        start_max_workers=1,
        control_max_workers=1,
    )
    start_finished = threading.Event()
    event_file = Path(event_path)
    event_lock = threading.Lock()

    def record(event: str) -> None:
        with event_lock, event_file.open("a", encoding="utf-8") as stream:
            stream.write(f"{event}\n")

    class Runtime:
        async def start(self) -> None:
            record("runtime.start")

        async def stop(self) -> None:
            record("runtime.stop")

    class SequentialCustody:
        def begin_shutdown(self) -> None:
            record("sequential.begin_shutdown")

        def finish_shutdown(self) -> SequentialHttpChallengeShutdownEvidence:
            record("sequential.finish_shutdown.enter")
            if not start_finished.wait(timeout=3.0):
                raise RuntimeError("stalled provider did not settle under host custody")
            record("sequential.finish_shutdown.exit")
            return SequentialHttpChallengeShutdownEvidence(
                admission_fenced=True,
                owner_lanes_observed=1,
                owner_threads_closed=1,
                destructive_settlement_failures=0,
            )

    class ComputerShutdown:
        def begin_shutdown(self) -> None:
            record("computer.begin_shutdown")

        def finish_shutdown(
            self,
            *,
            timeout_seconds: float,
        ) -> ComputerExecutionProcessGateShutdownResult:
            del timeout_seconds
            record("computer.finish_shutdown")
            return _complete_computer_shutdown_result()

    def stalled_provider_start() -> None:
        record("start.enter")
        # A synchronous provider call has no hard-cancellation primitive. This
        # scales the pinned 180-second Ollama deadline down while keeping it
        # longer than Uvicorn's request-drain window.
        threading.Event().wait(_SCALED_STALLED_PROVIDER_SECONDS)
        record("provider.timeout")
        record("start.exit")
        start_finished.set()

    class StalledProviderSequentialEndpoint:
        async def start(self, **_kwargs: object) -> None:
            await lanes.run_start(stalled_provider_start)

    custody = SequentialCustody()
    lifecycle = AppServerLifespan(
        mounted_runtime=Runtime(),
        computer_executions=ComputerShutdown(),
        memory_wake_worker=None,
        sequential_http_challenge_custody=custody,
        sequential_http_execution_lanes=lanes,
    )

    class RecordingLifecycle:
        async def start(self) -> None:
            await lifecycle.start()

        async def stop(self) -> None:
            await lifecycle.stop()
            record("lifespan.stop.complete")

    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    app = create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            lifespan_startup_service=RecordingLifecycle(),
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="local-secret",
                authority_scope=f"app_home:{app_home}",
            ),
            sequential_agent_runs_http_endpoint=StalledProviderSequentialEndpoint(),
        )
    )

    @app.get("/ready")
    async def ready() -> dict[str, bool]:
        return {"ready": True}

    with patch(
        "branespace.app.server.application.main.create_server_app",
        return_value=app,
    ):
        run_server(
            app_home=Path(app_home),
            host="127.0.0.1",
            port=port,
        )


def _signal_start_payload() -> object:
    descriptor = _descriptor()
    prepare_request = parse_sequential_run_prepare_request(
        {
            "schema_id": "agent.run.prepare_request.sequential_trusted_host.v1",
            "schema_version": 1,
            "agent_provider_id": "agent.example",
            "model_provider_id": "model.example",
            "model_id": "model-a",
            "presenter_session_id": None,
            "memory_mode": "disabled",
            "memory_recall_provider_id": None,
            "memory_observe_provider_id": None,
            "memory_scope_id": None,
            "resource_reference": descriptor.resource_reference,
            "computer_cwd": "/tmp",
            "computer_predicates": [
                {
                    "schema_id": "computer.execute.predicate.run_delegated.v1",
                    "schema_version": 1,
                    "predicate_ordinal": 1,
                    "approval_requirement": "run_delegated",
                    "predicate_kind": "exact_executable",
                    "executable": "/usr/bin/printf",
                }
            ],
            "computer_allowance": 1,
            "delegation_lifetime_seconds": 60,
            "request": {
                "schema_version": 1,
                "goal": [{"type": "text", "text": "signal shutdown"}],
            },
        }
    )
    packet = new_sequential_run_challenge_packet(
        challenge_id="00000000-0000-4000-8000-000000000001",
        safe_computer_resource_descriptor=descriptor,
        prepare_request=prepare_request,
        challenge_token=SequentialRunChallengeToken.from_transport_value(
            "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
        ),
    )
    return to_json_compatible(packet.to_transport_payload())


def _reserve_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _wait_for_http_ready(
    *,
    port: int,
    process: multiprocessing.Process,
) -> None:
    deadline = time.monotonic() + 6.0
    url = f"http://127.0.0.1:{port}/ready"
    while time.monotonic() < deadline:
        if not process.is_alive():
            raise AssertionError(f"server process exited early with {process.exitcode}")
        try:
            with urllib.request.urlopen(url, timeout=0.2) as response:
                if response.status == 200:
                    return
        except OSError, urllib.error.URLError:
            time.sleep(0.02)
    raise AssertionError("server process did not become ready")


def _wait_for_process_event(
    *,
    event_path: Path,
    process: multiprocessing.Process,
    expected: str,
    observed: list[str],
) -> None:
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        if not process.is_alive():
            raise AssertionError(
                f"server process exited before {expected}: {process.exitcode}; {observed}"
            )
        observed[:] = _read_process_events(event_path)
        if expected in observed:
            return
        time.sleep(0.02)
    raise AssertionError(f"server process did not emit {expected}: {observed}")


def _read_process_events(event_path: Path) -> list[str]:
    try:
        return event_path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []


async def _wait_for_thread_event(event: threading.Event) -> None:
    for _ in range(200):
        if event.is_set():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("thread call did not begin")


if __name__ == "__main__":
    unittest.main()
