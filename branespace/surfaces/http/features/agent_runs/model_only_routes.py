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
    parse_json_body,
    require_unpadded_request_string,
    sanitized_validation_errors,
)

router = APIRouter(prefix="/api/v1", tags=["agent-runs"])


@router.post("/agent-runs", response_model=AgentRunCommandResponse)
async def post_agent_run(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    verifier = services.local_http_command_authority_verifier
    command = services.agent_run_command
    if verifier is None or command is None:
        raise HTTPException(status_code=503, detail="Agent run command service was not configured.")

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
    invocation_request = validate_agent_run_request(body)
    agent_provider_id = require_unpadded_request_string(
        "agent_provider_id",
        invocation_request.agent_provider_id,
    )
    model_provider_id = require_unpadded_request_string(
        "model_provider_id",
        invocation_request.model_provider_id,
    )
    model_id = require_unpadded_request_string("model_id", invocation_request.model_id)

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
    )


def validate_agent_run_request(body: object) -> AgentRunCommandRequest:
    try:
        return AgentRunCommandRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
        ) from exc


def status_code_for_projection(projection: AgentRunCommandProjection) -> int:
    if projection.result_state == "idempotency_conflict":
        return 409
    if projection.result_state == "duplicate_in_progress":
        return 202
    return 200
