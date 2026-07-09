from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.settings import SettingListResponse

from .query_validation import require_unpadded_query_string

router = APIRouter(prefix="/api/v1", tags=["settings"])


@router.get("/settings", response_model=SettingListResponse)
def get_settings(
    services: Annotated[HttpServices, Depends(get_http_services)],
    scope_type: Annotated[str, Query(min_length=1)],
    scope_id: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> SettingListResponse:
    reader = services.setting_registry_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Setting registry service was not configured.",
        )
    normalized_scope_type = require_unpadded_query_string("scope_type", scope_type)
    normalized_scope_id = require_unpadded_query_string("scope_id", scope_id)
    return SettingListResponse.from_projection(
        reader.list_settings(
            scope_type=normalized_scope_type,
            scope_id=normalized_scope_id,
            limit=limit,
        )
    )
