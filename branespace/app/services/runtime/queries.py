from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.runtime.store import RuntimeReadError, read_jobs
from branespace.kernel.domain.runtime import Job

from .dtos import JobListResult, JobResult

DEFAULT_JOB_LIMIT = 50
MAX_JOB_LIMIT = 100


def list_jobs(
    *,
    home: Path | None,
    limit: int = DEFAULT_JOB_LIMIT,
) -> JobListResult:
    app_home = resolve_home(home)
    normalized_limit = validate_limit(limit)
    db_path = database_path(app_home)

    if not db_path.is_file():
        return JobListResult(
            app_home=app_home,
            database_error="database missing",
            limit=normalized_limit,
            returned_count=0,
            jobs=(),
        )

    try:
        jobs = read_jobs(db_path, limit=normalized_limit)
    except RuntimeReadError as exc:
        return JobListResult(
            app_home=app_home,
            database_error=str(exc),
            limit=normalized_limit,
            returned_count=0,
            jobs=(),
        )

    job_results = tuple(job_result(job) for job in jobs)
    return JobListResult(
        app_home=app_home,
        database_error=None,
        limit=normalized_limit,
        returned_count=len(job_results),
        jobs=job_results,
    )


def validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be an integer.")
    if value < 1:
        raise ValueError("limit must be positive.")
    if value > MAX_JOB_LIMIT:
        raise ValueError(f"limit must not exceed {MAX_JOB_LIMIT}.")
    return value


def job_result(job: Job) -> JobResult:
    return JobResult(
        id=job.id,
        job_type=job.job_type,
        state=job.state.value,
        payload=job.payload,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )
