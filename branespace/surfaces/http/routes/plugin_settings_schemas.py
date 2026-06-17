from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.plugin_settings_schemas import (
    PluginSettingsSchemaCatalogResponse,
)

router = APIRouter(prefix="/api/v1", tags=["plugin-settings-schemas"])


@router.get(
    "/plugin-settings-schemas",
    response_model=PluginSettingsSchemaCatalogResponse,
)
def get_plugin_settings_schemas(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> PluginSettingsSchemaCatalogResponse:
    reader = services.plugin_settings_schema_catalog_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Plugin settings schema catalog service was not configured.",
        )
    return PluginSettingsSchemaCatalogResponse.from_projection(
        reader.list_plugin_settings_schemas()
    )
