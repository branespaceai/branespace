from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.plugin_contracts import (
    PluginContractCatalogProjectionLimitExceeded,
)
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.plugin_contracts import PluginContractCatalogResponse

router = APIRouter(prefix="/api/v1", tags=["plugin-contracts"])


@router.get("/plugin-contracts", response_model=PluginContractCatalogResponse)
def get_plugin_contracts(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> PluginContractCatalogResponse:
    reader = services.plugin_contract_catalog_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Plugin contract catalog service was not configured.",
        )
    try:
        projection = reader.list_plugin_contracts()
    except PluginContractCatalogProjectionLimitExceeded as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return PluginContractCatalogResponse.from_projection(projection)
