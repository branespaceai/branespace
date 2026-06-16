from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.runtime import JobListResponse

router = APIRouter(prefix="/api/v1", tags=["runtime"])


@router.get("/jobs", response_model=JobListResponse)
def get_jobs(
    services: Annotated[HttpServices, Depends(get_http_services)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> JobListResponse:
    reader = services.runtime_job_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Runtime job service was not configured.",
        )
    return JobListResponse.from_projection(reader.list_jobs(limit=limit))
