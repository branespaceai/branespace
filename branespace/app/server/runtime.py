from __future__ import annotations

from pathlib import Path

from branespace.app.services.runtime import JobListResult, list_jobs
from branespace.surfaces.http.contracts.runtime import (
    JobListProjection,
    JobProjection,
)


class AppRuntimeJobReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def list_jobs(self, *, limit: int) -> JobListProjection:
        return job_list_projection_from_result(
            list_jobs(
                home=self._app_home,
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
                payload=job.payload,
                created_at=job.created_at,
                updated_at=job.updated_at,
            )
            for job in result.jobs
        ),
    )
