from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from branespace.kernel.domain.json_values import to_json_compatible
from branespace.surfaces.http.contracts.runtime import (
    JobListProjection,
    JobProjection,
    MoveListProjection,
    MoveProjection,
    RunListProjection,
    RunProjection,
)


class JobResponse(BaseModel):
    id: str
    job_type: str
    state: str
    payload: dict[str, Any]
    created_at: str
    updated_at: str

    @classmethod
    def from_projection(cls, job: JobProjection) -> JobResponse:
        return cls(
            id=job.id,
            job_type=job.job_type,
            state=job.state,
            payload=plain_payload(job.payload, label="job"),
            created_at=job.created_at,
            updated_at=job.updated_at,
        )


class JobListResponse(BaseModel):
    app_home: str
    database_error: str | None
    limit: int
    returned_count: int
    jobs: tuple[JobResponse, ...]

    @classmethod
    def from_projection(cls, projection: JobListProjection) -> JobListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            limit=projection.limit,
            returned_count=projection.returned_count,
            jobs=tuple(JobResponse.from_projection(job) for job in projection.jobs),
        )


class RunResponse(BaseModel):
    id: str
    job_id: str
    state: str
    created_at: str
    updated_at: str

    @classmethod
    def from_projection(cls, run: RunProjection) -> RunResponse:
        return cls(
            id=run.id,
            job_id=run.job_id,
            state=run.state,
            created_at=run.created_at,
            updated_at=run.updated_at,
        )


class RunListResponse(BaseModel):
    app_home: str
    database_error: str | None
    job_id: str
    limit: int
    returned_count: int
    runs: tuple[RunResponse, ...]

    @classmethod
    def from_projection(cls, projection: RunListProjection) -> RunListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            job_id=projection.job_id,
            limit=projection.limit,
            returned_count=projection.returned_count,
            runs=tuple(RunResponse.from_projection(run) for run in projection.runs),
        )


class MoveResponse(BaseModel):
    id: str
    run_id: str
    sequence: int
    move_type: str
    state: str
    payload: dict[str, Any]
    created_at: str
    updated_at: str

    @classmethod
    def from_projection(cls, move: MoveProjection) -> MoveResponse:
        return cls(
            id=move.id,
            run_id=move.run_id,
            sequence=move.sequence,
            move_type=move.move_type,
            state=move.state,
            payload=plain_payload(move.payload, label="move"),
            created_at=move.created_at,
            updated_at=move.updated_at,
        )


class MoveListResponse(BaseModel):
    app_home: str
    database_error: str | None
    run_id: str
    limit: int
    returned_count: int
    moves: tuple[MoveResponse, ...]

    @classmethod
    def from_projection(cls, projection: MoveListProjection) -> MoveListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            run_id=projection.run_id,
            limit=projection.limit,
            returned_count=projection.returned_count,
            moves=tuple(MoveResponse.from_projection(move) for move in projection.moves),
        )


def plain_payload(payload: Any, *, label: str) -> dict[str, Any]:
    compatible = to_json_compatible(payload)
    if not isinstance(compatible, dict):
        raise ValueError(f"{label} payload must be a JSON object.")
    return compatible
