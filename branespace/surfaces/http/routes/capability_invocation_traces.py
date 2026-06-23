from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.capability_invocation_traces import (
    CapabilityInvocationTraceListResponse,
)

router = APIRouter(prefix="/api/v1", tags=["capability-invocations"])


@router.get(
    "/capability-invocations/traces",
    response_model=CapabilityInvocationTraceListResponse,
)
def get_capability_invocation_traces(
    services: Annotated[HttpServices, Depends(get_http_services)],
    after_sequence: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> CapabilityInvocationTraceListResponse:
    reader = services.capability_invocation_trace_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Capability invocation trace service was not configured.",
        )
    return CapabilityInvocationTraceListResponse.from_projection(
        reader.list_traces(after_sequence=after_sequence, limit=limit)
    )
