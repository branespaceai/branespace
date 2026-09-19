from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_runtime.schemas import (
    PluginRuntimeInspectionResponse,
)

plugin_runtime_router = APIRouter(prefix="/api/v1", tags=["plugins"])


@plugin_runtime_router.get("/plugins/runtime", response_model=PluginRuntimeInspectionResponse)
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
