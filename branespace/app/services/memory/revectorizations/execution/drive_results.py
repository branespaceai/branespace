"""Internal outcomes of a Memory rebuild wake or startup scan."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID

from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.ports.memory.memory_revectorizations import (
    MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT,
)

from .acquisition import _MemoryRevectorizationJobAcquisitionLane

_MAX_RUNNER_ATTEMPTS_PER_WAKE = 5


class _MemoryRevectorizationJobDriveState(StrEnum):
    TERMINAL = "terminal"
    LIVE_UNAVAILABLE = "live_unavailable"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationJobDriveResult:
    """Content-free result of synchronously driving one exact Job wakeup."""

    state: _MemoryRevectorizationJobDriveState
    runner_attempt_count: int
    terminal_job_state: JobState | None = None

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryRevectorizationJobDriveState:
            raise ValueError("Memory revectorization Job drive result is invalid.")
        if (
            type(self.runner_attempt_count) is not int
            or self.runner_attempt_count < 0
            or self.runner_attempt_count > _MAX_RUNNER_ATTEMPTS_PER_WAKE
        ):
            raise ValueError("Memory revectorization Job drive result is invalid.")
        if self.state is _MemoryRevectorizationJobDriveState.TERMINAL:
            if type(self.terminal_job_state) is not JobState or self.terminal_job_state not in (
                JobState.COMPLETED,
                JobState.CANCELLED,
            ):
                raise ValueError("Memory revectorization Job drive result is invalid.")
        elif self.terminal_job_state is not None:
            raise ValueError("Memory revectorization Job drive result is invalid.")

    def __repr__(self) -> str:
        return "<Memory revectorization Job drive result>"


class _MemoryRevectorizationStartupRecoveryState(StrEnum):
    COMPLETED = "completed"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationStartupRecoveryResult:
    """Bounded aggregate without Job, provider, scope, or payload identities."""

    state: _MemoryRevectorizationStartupRecoveryState
    candidate_count: int
    terminal_count: int
    live_unavailable_count: int
    unavailable_count: int
    outcome_unknown_count: int

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryRevectorizationStartupRecoveryState:
            raise ValueError("Memory revectorization startup recovery result is invalid.")
        counts = (
            self.candidate_count,
            self.terminal_count,
            self.live_unavailable_count,
            self.unavailable_count,
            self.outcome_unknown_count,
        )
        if any(type(count) is not int or count < 0 for count in counts):
            raise ValueError("Memory revectorization startup recovery result is invalid.")
        classified_count = sum(counts[1:])
        if self.state is _MemoryRevectorizationStartupRecoveryState.COMPLETED:
            if (
                self.candidate_count > MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT
                or classified_count != self.candidate_count
            ):
                raise ValueError("Memory revectorization startup recovery result is invalid.")
        elif any(counts):
            raise ValueError("Memory revectorization startup recovery result is invalid.")

    def __repr__(self) -> str:
        return "<Memory revectorization startup recovery result>"


class _MemoryRevectorizationStartupDiscoveryState(StrEnum):
    COMPLETED = "completed"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationStartupDiscoveryResult:
    """One bounded, repr-hidden snapshot of exact live Job identities."""

    state: _MemoryRevectorizationStartupDiscoveryState
    job_ids: tuple[str, ...] = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryRevectorizationStartupDiscoveryState:
            raise ValueError("Memory revectorization startup discovery result is invalid.")
        if type(self.job_ids) is not tuple:
            raise ValueError("Memory revectorization startup discovery result is invalid.")
        if self.state is _MemoryRevectorizationStartupDiscoveryState.UNAVAILABLE:
            if self.job_ids:
                raise ValueError("Memory revectorization startup discovery result is invalid.")
            return
        if (
            len(self.job_ids) > MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT
            or any(_require_job_id(job_id) is None for job_id in self.job_ids)
            or len(set(self.job_ids)) != len(self.job_ids)
        ):
            raise ValueError("Memory revectorization startup discovery result is invalid.")

    def __repr__(self) -> str:
        return "<Memory revectorization startup discovery result>"


class _MemoryRevectorizationCoreDecisionState(StrEnum):
    LIVE = "live"
    LIVE_BUSY = "live_busy"
    TERMINAL = "terminal"
    OUTCOME_UNKNOWN = "outcome_unknown"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationCoreDecision:
    state: _MemoryRevectorizationCoreDecisionState
    lane: _MemoryRevectorizationJobAcquisitionLane | None = None
    terminal_job_state: JobState | None = None

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryRevectorizationCoreDecisionState:
            raise ValueError("Memory revectorization Core decision is invalid.")
        if self.state is _MemoryRevectorizationCoreDecisionState.LIVE:
            if (
                type(self.lane) is not _MemoryRevectorizationJobAcquisitionLane
                or self.terminal_job_state is not None
            ):
                raise ValueError("Memory revectorization Core decision is invalid.")
        elif self.state is _MemoryRevectorizationCoreDecisionState.TERMINAL:
            if (
                self.lane is not None
                or type(self.terminal_job_state) is not JobState
                or self.terminal_job_state not in (JobState.COMPLETED, JobState.CANCELLED)
            ):
                raise ValueError("Memory revectorization Core decision is invalid.")
        elif self.lane is not None or self.terminal_job_state is not None:
            raise ValueError("Memory revectorization Core decision is invalid.")

    def __repr__(self) -> str:
        return "<Memory revectorization Core decision>"


def _require_job_id(value: object) -> str | None:
    if type(value) is not str or not value or value != value.strip():
        return None
    try:
        parsed = UUID(value)
    except ValueError, AttributeError, TypeError:
        return None
    return value if str(parsed) == value else None


def _drive_result(
    state: _MemoryRevectorizationJobDriveState,
    *,
    runner_attempt_count: int = 0,
) -> _MemoryRevectorizationJobDriveResult:
    return _MemoryRevectorizationJobDriveResult(
        state=state,
        runner_attempt_count=runner_attempt_count,
    )


def _terminal_drive_result(
    *,
    runner_attempt_count: int,
    terminal_job_state: JobState | None,
) -> _MemoryRevectorizationJobDriveResult:
    return _MemoryRevectorizationJobDriveResult(
        state=_MemoryRevectorizationJobDriveState.TERMINAL,
        runner_attempt_count=runner_attempt_count,
        terminal_job_state=terminal_job_state,
    )


def _unavailable_recovery_result() -> _MemoryRevectorizationStartupRecoveryResult:
    return _MemoryRevectorizationStartupRecoveryResult(
        state=_MemoryRevectorizationStartupRecoveryState.UNAVAILABLE,
        candidate_count=0,
        terminal_count=0,
        live_unavailable_count=0,
        unavailable_count=0,
        outcome_unknown_count=0,
    )


def _unavailable_discovery_result() -> _MemoryRevectorizationStartupDiscoveryResult:
    return _MemoryRevectorizationStartupDiscoveryResult(
        state=_MemoryRevectorizationStartupDiscoveryState.UNAVAILABLE,
        job_ids=(),
    )
