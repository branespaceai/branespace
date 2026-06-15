from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.plugins import PluginPreflightResponse

router = APIRouter(prefix="/api/v1", tags=["plugins"])


@router.get("/plugins/preflight", response_model=PluginPreflightResponse)
def get_plugin_preflight(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> PluginPreflightResponse:
    reader = services.plugin_preflight_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Plugin preflight service was not configured.",
        )
    return PluginPreflightResponse.from_projection(reader.preflight())
