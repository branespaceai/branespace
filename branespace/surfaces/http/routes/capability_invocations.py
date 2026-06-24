from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.capability_invocations import (
    CapabilityInvocationCommandProjection,
)
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.capability_invocations import (
    CapabilityInvocationRequest,
    CapabilityInvocationResponse,
)

router = APIRouter(prefix="/api/v1", tags=["capability-invocations"])


@router.post(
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

    validated_idempotency_key = require_unpadded_header(
        "Idempotency-Key",
        idempotency_key,
    )
    body = await parse_json_body(request)
    invocation_request = validate_invocation_request(body)

    projection = command.invoke(
        authority_scope=authority.authority_scope,
        idempotency_key=validated_idempotency_key,
        caller_plugin_id=invocation_request.caller_plugin_id,
        capability_name=invocation_request.capability_name,
        provider_id=invocation_request.provider_id,
        payload=invocation_request.payload,
    )
    response = CapabilityInvocationResponse.from_projection(projection)
    return JSONResponse(
        status_code=status_code_for_projection(projection),
        content=response.model_dump(mode="json"),
    )


def require_unpadded_header(field_name: str, value: str | None) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be missing, empty, or padded.",
        )
    return value


async def parse_json_body(request: Request) -> object:
    try:
        return await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Malformed JSON request body.") from exc


def validate_invocation_request(body: object) -> CapabilityInvocationRequest:
    try:
        return CapabilityInvocationRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
        ) from exc


def sanitized_validation_errors(exc: ValidationError) -> list[dict[str, object]]:
    return [
        {
            "type": str(error.get("type", "value_error")),
            "loc": tuple(error.get("loc", ())),
            "msg": str(error.get("msg", "Invalid request body.")),
        }
        for error in exc.errors()
    ]


def status_code_for_projection(projection: CapabilityInvocationCommandProjection) -> int:
    if projection.result_state == "idempotency_conflict":
        return 409
    if projection.result_state == "duplicate_in_progress":
        return 202
    return 200
