from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from branespace.kernel.domain.json_values import to_json_compatible
from branespace.surfaces.http.contracts.runtime import (
    JobListProjection,
    JobProjection,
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
            payload=plain_payload(job.payload),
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


def plain_payload(payload: Any) -> dict[str, Any]:
    compatible = to_json_compatible(payload)
    if not isinstance(compatible, dict):
        raise ValueError("job payload must be a JSON object.")
    return compatible
