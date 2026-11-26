"""Closed process-currentness contracts for one ADR-123 execution custody."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Protocol

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    expire_sequential_run_delegation_at_access,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerExecutionIntent,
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


def _exact_cancellation_t1_delegation(
    *,
    current: SequentialRunDelegation,
    intent: SequentialRunComputerExecutionIntent,
    admission_revision: int,
) -> SequentialRunDelegation:
    """Recover only the exact post-T1 state hidden by one lawful expiry."""

    if (
        type(current) is not SequentialRunDelegation
        or type(intent) is not SequentialRunComputerExecutionIntent
        or type(admission_revision) is not int
        or current.active_operation_id is None
    ):
        raise ValueError("active computer T1 delegation lineage is unavailable.")
    if current.state in {
        SequentialRunDelegationState.ACTIVE,
        SequentialRunDelegationState.EXHAUSTED,
    }:
        if admission_revision != current.revision:
            raise ValueError("active computer T1 delegation revision drifted.")
        return current
    if (
        current.state is not SequentialRunDelegationState.EXPIRED
        or admission_revision != current.revision - 1
    ):
        raise ValueError("active computer T1 delegation revision drifted.")

    prior = replace(
        current,
        state=SequentialRunDelegationState.ACTIVE,
        revision=admission_revision,
        state_changed_at=intent.recorded_at,
    )
    reproduced = expire_sequential_run_delegation_at_access(
        prior,
        expected_revision=admission_revision,
        observed_at=current.state_changed_at,
    )
    if reproduced != current:
        raise ValueError("expired computer T1 delegation lineage is inconsistent.")
    return prior


def _delegation_matches_run_policy(
    *,
    delegation: SequentialRunDelegation,
    policy: Any,
) -> bool:
    try:
        scope = delegation.scope.payload
        return (
            scope["predicate_count"] == policy["predicate_count"]
            and scope["allowance_total"] == policy["computer_allowance"]
            and scope["command_origin"] in tuple(policy["allowed_origins"])
            and _delegation_lifetime_seconds(scope) == policy["delegation_lifetime_seconds"]
        )
    except Exception:
        return False


def _delegation_lifetime_seconds(scope: Any) -> int:
    from datetime import datetime

    consumed_at = datetime.fromisoformat(scope["consumed_at"].replace("Z", "+00:00"))
    expires_at = datetime.fromisoformat(scope["expires_at"].replace("Z", "+00:00"))
    return int((expires_at - consumed_at).total_seconds())
