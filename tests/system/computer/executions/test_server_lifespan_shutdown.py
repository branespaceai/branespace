from __future__ import annotations

import asyncio
import threading
import unittest

from branespace.app.server.application.lifespan import AppServerLifespan
from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    SequentialHttpChallengeOwnerShutdownError,
    SequentialHttpChallengeShutdownEvidence,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)


class ServerLifespanFailClosedShutdownTests(unittest.IsolatedAsyncioTestCase):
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
                "wake.stop",
                "computer.begin_shutdown",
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
        self.assertNotIn("computer.begin_shutdown", events)
        self.assertNotIn("runtime.stop", events)
        sequential_custody.release.set()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(stop_task, timeout=2)

        self.assertEqual(
            events,
            [
                "runtime.start",
                "sequential.begin_shutdown",
                "sequential.finish_shutdown",
                "computer.begin_shutdown",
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
                "wake.stop",
                "computer.begin_shutdown",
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


async def _wait_for_thread_event(event: threading.Event) -> None:
    for _ in range(200):
        if event.is_set():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("thread call did not begin")


if __name__ == "__main__":
    unittest.main()
