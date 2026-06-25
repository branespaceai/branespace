from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.capability_invocation_preflights import (
    CapabilityInvocationPreflightResponse,
)

router = APIRouter(prefix="/api/v1", tags=["capability-invocations"])


@router.get(
    "/capability-invocations/local-http-preflight",
    response_model=CapabilityInvocationPreflightResponse,
)
def get_local_http_capability_invocation_preflight(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> CapabilityInvocationPreflightResponse:
    verifier = services.local_http_command_authority_verifier
    reader = services.local_http_capability_invocation_preflight_reader
    if verifier is None:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP capability invocation preflight service was not configured.",
        )

    authority = verifier.verify(authorization_header=authorization)
    if not authority.allowed:
        raise HTTPException(status_code=401, detail=authority.reason)
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP capability invocation preflight service was not configured.",
        )

    caller_plugin_id = require_query_string(request, "caller_plugin_id")
    capability_name = require_query_string(request, "capability_name")
    provider_id = optional_query_string(request, "provider_id")

    return CapabilityInvocationPreflightResponse.from_projection(
        reader.inspect_preflight(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            provider_id=provider_id,
        )
    )


def require_query_string(request: Request, field_name: str) -> str:
    value = request.query_params.get(field_name)
    if value is None or not value or value != value.strip():
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be empty or padded.",
        )
    return value


def optional_query_string(request: Request, field_name: str) -> str | None:
    value = request.query_params.get(field_name)
    if value is None:
        return None
    return require_query_string(request, field_name)
