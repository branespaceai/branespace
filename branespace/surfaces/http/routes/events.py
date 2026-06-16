from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.events import EventListResponse

router = APIRouter(prefix="/api/v1", tags=["events"])


@router.get("/events", response_model=EventListResponse)
def get_events(
    services: Annotated[HttpServices, Depends(get_http_services)],
    after_sequence: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> EventListResponse:
    reader = services.event_ledger_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Event ledger service was not configured.",
        )
    return EventListResponse.from_projection(
        reader.list_events(after_sequence=after_sequence, limit=limit)
    )
