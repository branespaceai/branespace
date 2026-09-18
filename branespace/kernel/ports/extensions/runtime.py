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


class RuntimeStore(Protocol):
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
