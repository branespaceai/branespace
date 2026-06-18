from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.activated_plugin_contracts import (
    ActivatedPluginContractCatalogResponse,
)

router = APIRouter(prefix="/api/v1", tags=["activated-plugin-contracts"])


@router.get(
    "/activated-plugin-contracts",
    response_model=ActivatedPluginContractCatalogResponse,
)
def get_activated_plugin_contracts(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> ActivatedPluginContractCatalogResponse:
    reader = services.activated_plugin_contract_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Activated plugin contract service was not configured.",
        )
    return ActivatedPluginContractCatalogResponse.from_projection(
        reader.list_activated_plugin_contracts()
    )
