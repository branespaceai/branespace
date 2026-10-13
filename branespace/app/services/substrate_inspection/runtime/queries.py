from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.runtime import (
    Job,
    Move,
    Run,
    require_non_empty,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.extensions.runtime import RUNTIME_READ_FAILED_REASON, RuntimeReadError

from .dtos import JobListResult, JobResult, MoveListResult, MoveResult, RunListResult, RunResult

DEFAULT_RUNTIME_LIMIT = 50
MAX_RUNTIME_LIMIT = 100


def list_jobs(
    *,
    home: Path | None,
    limit: int = DEFAULT_RUNTIME_LIMIT,
    storage_provider: ConversationStorageProvider | None = None,
) -> JobListResult:
    app_home = resolve_home(home)
    normalized_limit = validate_limit(limit)
    try:
        with _runtime_reader(app_home, storage_provider) as store:
            jobs = store.read_jobs(limit=normalized_limit)
    except Exception as exc:
        return JobListResult(
            app_home=app_home,
            database_error=_read_error(exc),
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
    storage_provider: ConversationStorageProvider | None = None,
) -> RunListResult:
    app_home = resolve_home(home)
    normalized_job_id = require_non_empty("job_id", job_id)
    normalized_limit = validate_limit(limit)
    try:
        with _runtime_reader(app_home, storage_provider) as store:
            runs = store.read_runs_for_job(job_id=normalized_job_id, limit=normalized_limit)
    except Exception as exc:
        return RunListResult(
            app_home=app_home,
            database_error=_read_error(exc),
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
    storage_provider: ConversationStorageProvider | None = None,
) -> MoveListResult:
    app_home = resolve_home(home)
    normalized_run_id = require_non_empty("run_id", run_id)
    normalized_limit = validate_limit(limit)
    try:
        with _runtime_reader(app_home, storage_provider) as store:
            moves = store.read_moves_for_run(run_id=normalized_run_id, limit=normalized_limit)
    except Exception as exc:
        return MoveListResult(
            app_home=app_home,
            database_error=_read_error(exc),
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


@contextmanager
def _runtime_reader(home, storage_provider):
    provider = (
        select_core_storage(home).conversation_storage()
        if storage_provider is None
        else storage_provider
    )
    with provider.session(readonly=True) as session, session.read_snapshot():
        yield session.runtime


def _read_error(error):
    if isinstance(error, RuntimeReadError) and str(error) in {
        "runtime jobs contain invalid data.",
        "runtime runs contain invalid data.",
        "runtime moves contain invalid data.",
    }:
        return str(error)
    return RUNTIME_READ_FAILED_REASON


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
