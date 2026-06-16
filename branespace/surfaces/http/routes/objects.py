from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.objects import ObjectInspectionResponse

router = APIRouter(prefix="/api/v1", tags=["objects"])

SHA256_OBJECT_ID_PATTERN = r"^[0-9a-f]{64}$"


@router.get("/objects/{object_id}", response_model=ObjectInspectionResponse)
def get_object(
    object_id: Annotated[str, Path(pattern=SHA256_OBJECT_ID_PATTERN)],
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> ObjectInspectionResponse:
    reader = services.object_store_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Object store service was not configured.",
        )
    return ObjectInspectionResponse.from_projection(reader.inspect_object(object_id=object_id))
