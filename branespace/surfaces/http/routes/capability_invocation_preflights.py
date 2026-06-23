from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.capability_invocation_preflights import (
    CapabilityInvocationPreflightResponse,
)

router = APIRouter(prefix="/api/v1", tags=["capability-invocations"])


@router.get(
    "/capability-invocations/preflight",
    response_model=CapabilityInvocationPreflightResponse,
)
def get_capability_invocation_preflight(
    services: Annotated[HttpServices, Depends(get_http_services)],
    caller_plugin_id: Annotated[str, Query(min_length=1)],
    capability_name: Annotated[str, Query(min_length=1)],
    provider_id: Annotated[str | None, Query(min_length=1)] = None,
) -> CapabilityInvocationPreflightResponse:
    reader = services.capability_invocation_preflight_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Capability invocation preflight service was not configured.",
        )
    return CapabilityInvocationPreflightResponse.from_projection(
        reader.inspect_preflight(
            caller_plugin_id=require_unpadded_query_string(
                "caller_plugin_id",
                caller_plugin_id,
            ),
            capability_name=require_unpadded_query_string(
                "capability_name",
                capability_name,
            ),
            provider_id=require_optional_unpadded_query_string(
                "provider_id",
                provider_id,
            ),
        )
    )


def require_unpadded_query_string(field_name: str, value: str) -> str:
    if not value or value != value.strip():
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be empty or padded.",
        )
    return value


def require_optional_unpadded_query_string(
    field_name: str,
    value: str | None,
) -> str | None:
    if value is None:
        return None
    return require_unpadded_query_string(field_name, value)
