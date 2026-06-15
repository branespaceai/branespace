from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.capabilities import CapabilityCatalogResponse

router = APIRouter(prefix="/api/v1", tags=["capabilities"])


@router.get("/capabilities", response_model=CapabilityCatalogResponse)
def get_capabilities(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> CapabilityCatalogResponse:
    reader = services.capability_catalog_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Capability catalog service was not configured.",
        )
    return CapabilityCatalogResponse.from_projection(reader.list_capabilities())
