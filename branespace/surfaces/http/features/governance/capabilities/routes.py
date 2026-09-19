from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.capabilities.contracts import (
    CapabilityInvocationCommandProjection,
)
from branespace.surfaces.http.features.governance.capabilities.schemas import (
    CapabilityCatalogResponse,
    CapabilityInvocationPreflightResponse,
    CapabilityInvocationRequest,
    CapabilityInvocationResponse,
    CapabilityInvocationTraceListResponse,
)
from branespace.surfaces.http.transport.idempotency import require_idempotency_key
from branespace.surfaces.http.transport.request_validation import (
    parse_json_body,
    require_optional_unpadded_request_string,
    require_unpadded_request_string,
    sanitized_validation_errors,
)

capabilities_router = APIRouter(prefix="/api/v1", tags=["capabilities"])


@capabilities_router.get("/capabilities", response_model=CapabilityCatalogResponse)
def get_capabilities(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> CapabilityCatalogResponse:
    reader = services.capability_catalog_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Capability catalog service was not configured.",
        )
    return CapabilityCatalogResponse.from_projection(reader.list_capabilities())


capability_invocations_router = APIRouter(prefix="/api/v1", tags=["capability-invocations"])


@capability_invocations_router.post(
    "/capability-invocations",
    response_model=CapabilityInvocationResponse,
)
async def post_capability_invocation(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    verifier = services.local_http_command_authority_verifier
    command = services.capability_invocation_command
    if verifier is None or command is None:
        raise HTTPException(
            status_code=503,
            detail="Capability invocation command service was not configured.",
        )

    authority = verifier.verify(authorization_header=authorization)
    if not authority.allowed:
        raise HTTPException(status_code=401, detail=authority.reason)
    if authority.authority_scope is None:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP command authority scope was not configured.",
        )

    validated_idempotency_key = require_idempotency_key(
        "Idempotency-Key",
        idempotency_key,
    )
    body = await parse_json_body(request)
    invocation_request = validate_invocation_request(body)
    caller_plugin_id = require_unpadded_request_string(
        "caller_plugin_id",
        invocation_request.caller_plugin_id,
    )
    capability_name = require_unpadded_request_string(
        "capability_name",
        invocation_request.capability_name,
    )
    provider_id = require_optional_unpadded_request_string(
        "provider_id",
        invocation_request.provider_id,
    )

    projection = command.invoke(
        authority_scope=authority.authority_scope,
        idempotency_key=validated_idempotency_key,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        provider_id=provider_id,
        payload=invocation_request.payload,
    )
    response = CapabilityInvocationResponse.from_projection(projection)
    return JSONResponse(
        status_code=status_code_for_projection(projection),
        content=response.model_dump(mode="json"),
    )


def validate_invocation_request(body: object) -> CapabilityInvocationRequest:
    try:
        return CapabilityInvocationRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
        ) from exc


def status_code_for_projection(projection: CapabilityInvocationCommandProjection) -> int:
    if projection.result_state == "idempotency_conflict":
        return 409
    if projection.result_state == "duplicate_in_progress":
        return 202
    return 200


capability_invocation_local_http_preflights_router = APIRouter(
    prefix="/api/v1", tags=["capability-invocations"]
)


@capability_invocation_local_http_preflights_router.get(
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


capability_invocation_preflights_router = APIRouter(
    prefix="/api/v1", tags=["capability-invocations"]
)


@capability_invocation_preflights_router.get(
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


capability_invocation_traces_router = APIRouter(prefix="/api/v1", tags=["capability-invocations"])


@capability_invocation_traces_router.get(
    "/capability-invocations/traces",
    response_model=CapabilityInvocationTraceListResponse,
)
def get_capability_invocation_traces(
    services: Annotated[HttpServices, Depends(get_http_services)],
    after_sequence: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> CapabilityInvocationTraceListResponse:
    reader = services.capability_invocation_trace_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Capability invocation trace service was not configured.",
        )
    return CapabilityInvocationTraceListResponse.from_projection(
        reader.list_traces(after_sequence=after_sequence, limit=limit)
    )
