from __future__ import annotations

from pathlib import Path

from branespace.app.services.runtime import (
    JobListResult,
    MoveListResult,
    RunListResult,
    list_jobs,
    list_moves,
    list_runs,
)
from branespace.surfaces.http.contracts.runtime import (
    JobListProjection,
    JobProjection,
    MoveListProjection,
    MoveProjection,
    RunListProjection,
    RunProjection,
)


class AppRuntimeReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def list_jobs(self, *, limit: int) -> JobListProjection:
        return job_list_projection_from_result(
            list_jobs(
                home=self._app_home,
                limit=limit,
            )
        )

    def list_runs(self, *, job_id: str, limit: int) -> RunListProjection:
        return run_list_projection_from_result(
            list_runs(
                home=self._app_home,
                job_id=job_id,
                limit=limit,
            )
        )

    def list_moves(self, *, run_id: str, limit: int) -> MoveListProjection:
        return move_list_projection_from_result(
            list_moves(
                home=self._app_home,
                run_id=run_id,
                limit=limit,
            )
        )


def job_list_projection_from_result(result: JobListResult) -> JobListProjection:
    return JobListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        limit=result.limit,
        returned_count=result.returned_count,
        jobs=tuple(
            JobProjection(
                id=job.id,
                job_type=job.job_type,
                state=job.state,
                payload_keys=job.payload_keys,
                payload_redacted=job.payload_redacted,
                created_at=job.created_at,
                updated_at=job.updated_at,
            )
            for job in result.jobs
        ),
    )


def run_list_projection_from_result(result: RunListResult) -> RunListProjection:
    return RunListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        job_id=result.job_id,
        limit=result.limit,
        returned_count=result.returned_count,
        runs=tuple(
            RunProjection(
                id=run.id,
                job_id=run.job_id,
                state=run.state,
                created_at=run.created_at,
                updated_at=run.updated_at,
            )
            for run in result.runs
        ),
    )


def move_list_projection_from_result(result: MoveListResult) -> MoveListProjection:
    return MoveListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        run_id=result.run_id,
        limit=result.limit,
        returned_count=result.returned_count,
        moves=tuple(
            MoveProjection(
                id=move.id,
                run_id=move.run_id,
                sequence=move.sequence,
                move_type=move.move_type,
                state=move.state,
                payload_keys=move.payload_keys,
                payload_redacted=move.payload_redacted,
                created_at=move.created_at,
                updated_at=move.updated_at,
            )
            for move in result.moves
        ),
    )
