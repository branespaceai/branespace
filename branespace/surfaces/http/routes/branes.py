from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.branes import BraneListResponse

router = APIRouter(prefix="/api/v1", tags=["branes"])


@router.get("/branes", response_model=BraneListResponse)
def get_branes(
    services: Annotated[HttpServices, Depends(get_http_services)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> BraneListResponse:
    reader = services.brane_registry_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Brane registry service was not configured.",
        )
    return BraneListResponse.from_projection(reader.list_branes(limit=limit))
