from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agent_runs.contracts import AgentRunCommandProjection
from branespace.surfaces.http.features.agent_runs.schemas import (
    AgentRunCommandRequest,
    AgentRunCommandResponse,
)
from branespace.surfaces.http.transport.idempotency import require_idempotency_key
from branespace.surfaces.http.transport.request_validation import (
    parse_bounded_json_body,
    require_unpadded_request_string,
    sanitized_validation_errors,
)

router = APIRouter(prefix="/api/v1", tags=["agent-runs"])
NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_AGENT_RUN_REQUEST_BYTES = 65_536


@router.post("/agent-runs", response_model=AgentRunCommandResponse)
async def post_agent_run(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    verifier = services.local_http_command_authority_verifier
    command = services.agent_run_command
    if verifier is None or command is None:
        raise HTTPException(
            status_code=503,
            detail="Agent run command service was not configured.",
            headers=NO_STORE_HEADERS,
        )

    if type(authorization) is not list or len(authorization) != 1:
        raise HTTPException(
            status_code=401,
            detail="Exactly one Authorization header is required.",
            headers=NO_STORE_HEADERS,
        )
    try:
        authority = verifier.verify(authorization_header=authorization[0])
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP command authority verifier is unavailable.",
            headers=NO_STORE_HEADERS,
        ) from exc
    if not authority.allowed:
        raise HTTPException(
            status_code=401,
            detail=authority.reason,
            headers=NO_STORE_HEADERS,
        )
    if authority.authority_scope is None:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP command authority scope was not configured.",
            headers=NO_STORE_HEADERS,
        )

    candidate = (
        idempotency_key[0]
        if type(idempotency_key) is list
        and len(idempotency_key) == 1
        and type(idempotency_key[0]) is str
        else None
    )
    try:
        validated_idempotency_key = require_idempotency_key(
            "Idempotency-Key",
            candidate,
        )
    except HTTPException as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
            headers=NO_STORE_HEADERS,
        ) from exc
    try:
        collision = verifier.idempotency_key_collides_with_authority(
            idempotency_key=validated_idempotency_key,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP command authority verifier is unavailable.",
            headers=NO_STORE_HEADERS,
        ) from exc
    if type(collision) is not bool:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP command authority verifier is unavailable.",
            headers=NO_STORE_HEADERS,
        )
    if collision:
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key must not collide with command authority.",
            headers=NO_STORE_HEADERS,
        )
    body = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_AGENT_RUN_REQUEST_BYTES,
        headers=NO_STORE_HEADERS,
    )
    invocation_request = validate_agent_run_request(body)
    agent_provider_id = require_unpadded_request_string(
        "agent_provider_id",
        invocation_request.agent_provider_id,
        headers=NO_STORE_HEADERS,
    )
    model_provider_id = require_unpadded_request_string(
        "model_provider_id",
        invocation_request.model_provider_id,
        headers=NO_STORE_HEADERS,
    )
    model_id = require_unpadded_request_string(
        "model_id",
        invocation_request.model_id,
        headers=NO_STORE_HEADERS,
    )

    projection = await run_in_threadpool(
        command.invoke,
        authority_scope=authority.authority_scope,
        idempotency_key=validated_idempotency_key,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        request_payload=invocation_request.request.model_dump(mode="json"),
    )
    response = AgentRunCommandResponse.from_projection(projection)
    return JSONResponse(
        status_code=status_code_for_projection(projection),
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


def validate_agent_run_request(body: object) -> AgentRunCommandRequest:
    try:
        return AgentRunCommandRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from exc


def status_code_for_projection(projection: AgentRunCommandProjection) -> int:
    if projection.result_state == "idempotency_conflict":
        return 409
    if projection.result_state == "duplicate_in_progress":
        return 202
    return 200
