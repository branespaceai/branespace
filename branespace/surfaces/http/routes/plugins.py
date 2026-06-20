from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.plugins import (
    PluginListResponse,
    PluginPreflightResponse,
    PluginRuntimeInspectionResponse,
)

router = APIRouter(prefix="/api/v1", tags=["plugins"])


@router.get("/plugins", response_model=PluginListResponse)
def get_plugins(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> PluginListResponse:
    reader = services.plugin_list_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Plugin list service was not configured.",
        )
    return PluginListResponse.from_projection(reader.list_plugins())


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


@router.get("/plugins/runtime", response_model=PluginRuntimeInspectionResponse)
def get_plugin_runtime(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> PluginRuntimeInspectionResponse:
    reader = services.plugin_runtime_inspection_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Plugin runtime inspection service was not configured.",
        )
    return PluginRuntimeInspectionResponse.from_projection(reader.inspect_runtime())
