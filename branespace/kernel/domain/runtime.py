from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

RUNTIME_EVENT_SOURCE = "kernel.runtime"
JOB_CREATED_EVENT_TYPE = "kernel.job.created"
JOB_STATE_CHANGED_EVENT_TYPE = "kernel.job.state_changed"
RUN_CREATED_EVENT_TYPE = "kernel.run.created"
RUN_STATE_CHANGED_EVENT_TYPE = "kernel.run.state_changed"
MOVE_CREATED_EVENT_TYPE = "kernel.move.created"
MOVE_STATE_CHANGED_EVENT_TYPE = "kernel.move.state_changed"


class RuntimeValidationError(ValueError):
    """Raised when job, run, or move data violates runtime invariants."""


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class MoveState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


JOB_TRANSITIONS = {
    JobState.QUEUED: frozenset({JobState.RUNNING, JobState.CANCELLED}),
    JobState.RUNNING: frozenset({JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED}),
    JobState.COMPLETED: frozenset(),
    JobState.FAILED: frozenset(),
    JobState.CANCELLED: frozenset(),
}

RUN_TRANSITIONS = {
    RunState.QUEUED: frozenset({RunState.RUNNING, RunState.CANCELLED}),
    RunState.RUNNING: frozenset({RunState.COMPLETED, RunState.FAILED, RunState.CANCELLED}),
    RunState.COMPLETED: frozenset(),
    RunState.FAILED: frozenset(),
    RunState.CANCELLED: frozenset(),
}

MOVE_TRANSITIONS = {
    MoveState.PENDING: frozenset({MoveState.RUNNING, MoveState.SKIPPED}),
    MoveState.RUNNING: frozenset({MoveState.COMPLETED, MoveState.FAILED}),
    MoveState.COMPLETED: frozenset(),
    MoveState.FAILED: frozenset(),
    MoveState.SKIPPED: frozenset(),
}


@dataclass(frozen=True)
class Job:
    id: str
    job_type: str
    state: JobState
    payload: Mapping[str, Any]
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        require_non_empty("id", self.id)
        require_non_empty("job_type", self.job_type)
        validate_payload(self.payload)


@dataclass(frozen=True)
class Run:
    id: str
    job_id: str
    state: RunState
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        require_non_empty("id", self.id)
        require_non_empty("job_id", self.job_id)


@dataclass(frozen=True)
class Move:
    id: str
    run_id: str
    sequence: int
    move_type: str
    state: MoveState
    payload: Mapping[str, Any]
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        require_non_empty("id", self.id)
        require_non_empty("run_id", self.run_id)
        require_non_empty("move_type", self.move_type)
        if self.sequence < 1:
            raise RuntimeValidationError("move sequence must be positive.")
        validate_payload(self.payload)


def validate_job_transition(current: JobState, next_state: JobState) -> None:
    validate_transition("job", current, next_state, JOB_TRANSITIONS)


def validate_run_transition(current: RunState, next_state: RunState) -> None:
    validate_transition("run", current, next_state, RUN_TRANSITIONS)


def validate_move_transition(current: MoveState, next_state: MoveState) -> None:
    validate_transition("move", current, next_state, MOVE_TRANSITIONS)


def validate_transition(
    label: str,
    current: StrEnum,
    next_state: StrEnum,
    transitions: Mapping[StrEnum, frozenset[StrEnum]],
) -> None:
    if next_state not in transitions[current]:
        raise RuntimeValidationError(
            f"invalid {label} state transition: {current.value} -> {next_state.value}."
        )


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise RuntimeValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise RuntimeValidationError(f"{field_name} must not be empty or padded.")
    return value


def validate_payload(value: Mapping[str, Any]) -> None:
    if not isinstance(value, Mapping):
        raise RuntimeValidationError("runtime payload must be an object.")
