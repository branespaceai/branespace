from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from branespace.kernel.domain.branes import RelationTargetType
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.relations import RelationListResponse

from .query_validation import require_unpadded_query_string

router = APIRouter(prefix="/api/v1", tags=["relations"])


@router.get("/relations", response_model=RelationListResponse)
def get_relations(
    services: Annotated[HttpServices, Depends(get_http_services)],
    target_type: Annotated[RelationTargetType, Query()],
    target_id: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> RelationListResponse:
    reader = services.relation_registry_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Relation registry service was not configured.",
        )
    normalized_target_id = require_unpadded_query_string("target_id", target_id)
    return RelationListResponse.from_projection(
        reader.list_relations(
            target_type=target_type.value,
            target_id=normalized_target_id,
            limit=limit,
        )
    )
