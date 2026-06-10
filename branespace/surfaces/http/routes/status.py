from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.status import KernelStatusResponse

router = APIRouter(prefix="/api/v1", tags=["status"])


@router.get("/status", response_model=KernelStatusResponse)
def get_status(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> KernelStatusResponse:
    return KernelStatusResponse.from_domain(services.status_service.status())
