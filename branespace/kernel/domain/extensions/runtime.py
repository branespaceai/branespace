from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    validate_json_object,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretValueValidationError,
    validate_no_raw_secret_values,
)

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
        object.__setattr__(self, "id", require_non_empty("id", self.id))
        object.__setattr__(self, "job_type", require_non_empty("job_type", self.job_type))
        object.__setattr__(self, "state", validate_job_state(self.state))
        object.__setattr__(self, "created_at", require_non_empty("created_at", self.created_at))
        object.__setattr__(self, "updated_at", require_non_empty("updated_at", self.updated_at))
        validate_payload(self.payload)
        object.__setattr__(self, "payload", freeze_json_like(self.payload))


@dataclass(frozen=True)
class Run:
    id: str
    job_id: str
    state: RunState
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", require_non_empty("id", self.id))
        object.__setattr__(self, "job_id", require_non_empty("job_id", self.job_id))
        object.__setattr__(self, "state", validate_run_state_value(self.state))
        object.__setattr__(self, "created_at", require_non_empty("created_at", self.created_at))
        object.__setattr__(self, "updated_at", require_non_empty("updated_at", self.updated_at))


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
        object.__setattr__(self, "id", require_non_empty("id", self.id))
        object.__setattr__(self, "run_id", require_non_empty("run_id", self.run_id))
        object.__setattr__(self, "move_type", require_non_empty("move_type", self.move_type))
        object.__setattr__(self, "state", validate_move_state_value(self.state))
        object.__setattr__(self, "created_at", require_non_empty("created_at", self.created_at))
        object.__setattr__(self, "updated_at", require_non_empty("updated_at", self.updated_at))
        if isinstance(self.sequence, bool) or not isinstance(self.sequence, int):
            raise RuntimeValidationError("move sequence must be an integer.")
        if self.sequence < 1:
            raise RuntimeValidationError("move sequence must be positive.")
        validate_payload(self.payload)
        object.__setattr__(self, "payload", freeze_json_like(self.payload))


def validate_job_transition(current: JobState, next_state: JobState) -> None:
    validate_transition("job", current, next_state, JOB_TRANSITIONS)


def validate_run_transition(current: RunState, next_state: RunState) -> None:
    validate_transition("run", current, next_state, RUN_TRANSITIONS)


def validate_move_transition(current: MoveState, next_state: MoveState) -> None:
    validate_transition("move", current, next_state, MOVE_TRANSITIONS)


def is_terminal_job_state(state: JobState) -> bool:
    return not JOB_TRANSITIONS[state]


def is_terminal_run_state(state: RunState) -> bool:
    return not RUN_TRANSITIONS[state]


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
    try:
        validate_json_object(value)
    except JsonValueValidationError as exc:
        raise RuntimeValidationError("runtime payload must be an object.") from exc
    try:
        validate_no_raw_secret_values(value)
    except SecretValueValidationError as exc:
        raise RuntimeValidationError("runtime payload must not contain raw secret values.") from exc


def validate_job_state(value: JobState | str) -> JobState:
    return validate_state("job state", value, JobState)


def validate_run_state_value(value: RunState | str) -> RunState:
    return validate_state("run state", value, RunState)


def validate_move_state_value(value: MoveState | str) -> MoveState:
    return validate_state("move state", value, MoveState)


def validate_state[StateT: StrEnum](
    label: str,
    value: StateT | str,
    enum_type: type[StateT],
) -> StateT:
    if isinstance(value, enum_type):
        return value
    if isinstance(value, str):
        try:
            return enum_type(value)
        except ValueError as exc:
            raise RuntimeValidationError(f"{label} is not supported.") from exc
    raise RuntimeValidationError(f"{label} must be a string.")
