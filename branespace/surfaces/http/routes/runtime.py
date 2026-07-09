from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.runtime import (
    JobListResponse,
    MoveListResponse,
    RunListResponse,
)

from .query_validation import require_unpadded_query_string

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


@router.get("/runs", response_model=RunListResponse)
def get_runs(
    services: Annotated[HttpServices, Depends(get_http_services)],
    job_id: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> RunListResponse:
    reader = services.runtime_run_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Runtime run service was not configured.",
        )
    normalized_job_id = require_unpadded_query_string("job_id", job_id)
    return RunListResponse.from_projection(
        reader.list_runs(
            job_id=normalized_job_id,
            limit=limit,
        )
    )


@router.get("/moves", response_model=MoveListResponse)
def get_moves(
    services: Annotated[HttpServices, Depends(get_http_services)],
    run_id: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> MoveListResponse:
    reader = services.runtime_move_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Runtime move service was not configured.",
        )
    normalized_run_id = require_unpadded_query_string("run_id", run_id)
    return MoveListResponse.from_projection(
        reader.list_moves(
            run_id=normalized_run_id,
            limit=limit,
        )
    )
