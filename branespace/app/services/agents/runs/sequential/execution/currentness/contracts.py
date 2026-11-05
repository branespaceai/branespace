"""Closed process-currentness contracts for one ADR-123 execution custody."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.extensions.runtime import Job, Run


class SequentialExecutionCurrentnessState(StrEnum):
    READY = "ready"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


class SequentialExecutionLifecycleCurrentnessPhase(StrEnum):
    INITIALIZATION = "initialization"
    TERMINAL_TRANSACTION = "terminal_transaction"
    TERMINAL_READBACK = "terminal_readback"
    CANCELLATION_TRANSACTION = "cancellation_transaction"


_CURRENTNESS_REASONS = {
    SequentialExecutionCurrentnessState.READY: "current",
    SequentialExecutionCurrentnessState.DENIED: "binding_or_authority_changed",
    SequentialExecutionCurrentnessState.UNAVAILABLE: "currentness_unavailable",
}


@dataclass(frozen=True, slots=True)
class SequentialExecutionCurrentnessResult:
    """One provider-free, closed currentness classification."""

    state: SequentialExecutionCurrentnessState
    reason_code: str

    def __post_init__(self) -> None:
        if (
            type(self.state) is not SequentialExecutionCurrentnessState
            or self.reason_code != _CURRENTNESS_REASONS.get(self.state)
        ):
            raise ValueError("sequential execution currentness result is invalid.")

    @property
    def ready(self) -> bool:
        return self.state is SequentialExecutionCurrentnessState.READY


SEQUENTIAL_EXECUTION_CURRENT = SequentialExecutionCurrentnessResult(
    SequentialExecutionCurrentnessState.READY,
    "current",
)
SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED = SequentialExecutionCurrentnessResult(
    SequentialExecutionCurrentnessState.DENIED,
    "binding_or_authority_changed",
)
SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE = SequentialExecutionCurrentnessResult(
    SequentialExecutionCurrentnessState.UNAVAILABLE,
    "currentness_unavailable",
)


class SequentialExecutionLifecycleCurrentness(Protocol):
    """Narrow external predicate consumed by terminal/cancellation fences."""

    def inspect_lifecycle_currentness(
        self,
        *,
        phase: SequentialExecutionLifecycleCurrentnessPhase,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        storage_phase,
        transaction_scope=None,
    ) -> SequentialExecutionCurrentnessResult: ...
