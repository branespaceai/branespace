"""Lifecycle participants with explicit shutdown outcomes for server tests."""

from __future__ import annotations

import threading
from collections.abc import Callable

from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpChallengeOwnerShutdownError,
    SequentialHttpChallengeShutdownEvidence,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)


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

    def begin_shutdown(self) -> None:
        self.events.append("relevance.begin_shutdown")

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
