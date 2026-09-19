from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.extensions.runtime.store import (
    RuntimeReadError,
    read_jobs,
    read_moves_for_run,
    read_runs_for_job,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    Move,
    Run,
    require_non_empty,
)

from .dtos import JobListResult, JobResult, MoveListResult, MoveResult, RunListResult, RunResult

DEFAULT_RUNTIME_LIMIT = 50
MAX_RUNTIME_LIMIT = 100


def list_jobs(
    *,
    home: Path | None,
    limit: int = DEFAULT_RUNTIME_LIMIT,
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


def list_runs(
    *,
    home: Path | None,
    job_id: str,
    limit: int = DEFAULT_RUNTIME_LIMIT,
) -> RunListResult:
    app_home = resolve_home(home)
    normalized_job_id = require_non_empty("job_id", job_id)
    normalized_limit = validate_limit(limit)
    db_path = database_path(app_home)

    if not db_path.is_file():
        return RunListResult(
            app_home=app_home,
            database_error="database missing",
            job_id=normalized_job_id,
            limit=normalized_limit,
            returned_count=0,
            runs=(),
        )

    try:
        runs = read_runs_for_job(
            db_path,
            job_id=normalized_job_id,
            limit=normalized_limit,
        )
    except RuntimeReadError as exc:
        return RunListResult(
            app_home=app_home,
            database_error=str(exc),
            job_id=normalized_job_id,
            limit=normalized_limit,
            returned_count=0,
            runs=(),
        )

    run_results = tuple(run_result(run) for run in runs)
    return RunListResult(
        app_home=app_home,
        database_error=None,
        job_id=normalized_job_id,
        limit=normalized_limit,
        returned_count=len(run_results),
        runs=run_results,
    )


def list_moves(
    *,
    home: Path | None,
    run_id: str,
    limit: int = DEFAULT_RUNTIME_LIMIT,
) -> MoveListResult:
    app_home = resolve_home(home)
    normalized_run_id = require_non_empty("run_id", run_id)
    normalized_limit = validate_limit(limit)
    db_path = database_path(app_home)

    if not db_path.is_file():
        return MoveListResult(
            app_home=app_home,
            database_error="database missing",
            run_id=normalized_run_id,
            limit=normalized_limit,
            returned_count=0,
            moves=(),
        )

    try:
        moves = read_moves_for_run(
            db_path,
            run_id=normalized_run_id,
            limit=normalized_limit,
        )
    except RuntimeReadError as exc:
        return MoveListResult(
            app_home=app_home,
            database_error=str(exc),
            run_id=normalized_run_id,
            limit=normalized_limit,
            returned_count=0,
            moves=(),
        )

    move_results = tuple(move_result(move) for move in moves)
    return MoveListResult(
        app_home=app_home,
        database_error=None,
        run_id=normalized_run_id,
        limit=normalized_limit,
        returned_count=len(move_results),
        moves=move_results,
    )


def validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be an integer.")
    if value < 1:
        raise ValueError("limit must be positive.")
    if value > MAX_RUNTIME_LIMIT:
        raise ValueError(f"limit must not exceed {MAX_RUNTIME_LIMIT}.")
    return value


def job_result(job: Job) -> JobResult:
    return JobResult(
        id=job.id,
        job_type=job.job_type,
        state=job.state.value,
        payload_keys=payload_keys(job.payload),
        payload_redacted=True,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def run_result(run: Run) -> RunResult:
    return RunResult(
        id=run.id,
        job_id=run.job_id,
        state=run.state.value,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def move_result(move: Move) -> MoveResult:
    return MoveResult(
        id=move.id,
        run_id=move.run_id,
        sequence=move.sequence,
        move_type=move.move_type,
        state=move.state.value,
        payload_keys=payload_keys(move.payload),
        payload_redacted=True,
        created_at=move.created_at,
        updated_at=move.updated_at,
    )


def payload_keys(payload) -> tuple[str, ...]:
    return tuple(sorted(str(key) for key in payload))
