from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)


class RuntimeReadError(RuntimeError):
    """Runtime inspection could not return a complete valid page."""


RUNTIME_READ_FAILED_REASON = "runtime state could not be read."


class RuntimeStore(Protocol):
    def read_jobs(self, *, limit: int) -> tuple[Job, ...]: ...

    def read_jobs_for_invocation(
        self, *, job_type: str, invocation_id: str, limit: int
    ) -> tuple[Job, ...]:
        """Bounded exact-string correlation, ordered by creation time then ID."""
        ...

    def read_runs_for_job(self, *, job_id: str, limit: int) -> tuple[Run, ...]: ...

    def read_moves_for_run(
        self, *, run_id: str, limit: int, after_sequence: int = 0
    ) -> tuple[Move, ...]: ...

    def count_moves_for_run(self, *, run_id: str) -> int:
        """Aggregate on this session's snapshot without materializing Move rows."""
        ...

    def create_job(self, *, job_type: str, payload: Mapping[str, Any]) -> Job: ...

    def get_job(self, job_id: str) -> Job | None: ...

    def list_jobs(self) -> tuple[Job, ...]: ...

    def update_job_state(self, *, job_id: str, state: JobState) -> Job: ...

    def create_run(self, *, job_id: str) -> Run: ...

    def get_run(self, run_id: str) -> Run | None: ...

    def list_runs_for_job(self, job_id: str) -> tuple[Run, ...]: ...

    def update_run_state(self, *, run_id: str, state: RunState) -> Run: ...

    def create_move(
        self,
        *,
        run_id: str,
        move_type: str,
        payload: Mapping[str, Any],
    ) -> Move: ...

    def get_move(self, move_id: str) -> Move | None: ...

    def update_move_state(self, *, move_id: str, state: MoveState) -> Move: ...

    def list_moves_for_run(self, run_id: str) -> tuple[Move, ...]: ...
