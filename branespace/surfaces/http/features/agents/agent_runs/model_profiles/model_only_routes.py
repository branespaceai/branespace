from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.contracts import (
    AgentRunCommandAdmissionPaused,
    AgentRunCommandProjection,
    AgentRunModelAuthorityEndpoint,
    AgentRunModelAuthorityEndpointOutcomeUnknown,
    AgentRunModelAuthorityEndpointRejected,
    AgentRunModelAuthorityEndpointUnavailable,
    AgentRunModelAuthorityProjection,
)
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.schemas import (
    AgentRunCommandRequest,
    AgentRunCommandResponse,
    AgentRunModelAuthorityRequest,
    AgentRunModelAuthorityResponse,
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
MAX_AGENT_RUN_AUTHORITY_REQUEST_BYTES = 8_192


@router.get(
    "/agent-runs/model-authority",
    response_model=AgentRunModelAuthorityResponse,
)
async def get_agent_run_model_authority(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_local_http_authority(services, authorization)
    selection = require_agent_run_model_authority_query(request)
    if selection.grant_kind is not None:
        raise_http_error(422, "Grant kind is not accepted for authorization inspection.")
    endpoint = require_model_authority_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.inspect,
            **selection.model_dump(exclude_none=True, exclude_defaults=True),
        )
    except AgentRunModelAuthorityEndpointRejected:
        raise_http_error(422, "Exact model authorization selection was rejected.")
    except AgentRunModelAuthorityEndpointUnavailable:
        raise_http_error(503, "Exact model authorization service is temporarily unavailable.")
    return model_authority_response(projection)


@router.put(
    "/agent-runs/model-authority",
    response_model=AgentRunModelAuthorityResponse,
)
async def put_agent_run_model_authority(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_local_http_authority(services, authorization)
    require_no_idempotency_key(request)
    selection = await parse_agent_run_model_authority_request(request)
    if "grant_kind" in selection.model_fields_set:
        raise_http_error(422, "Grant kind is not accepted for authorization grant.")
    endpoint = require_model_authority_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.grant,
            **selection.model_dump(exclude_none=True, exclude_defaults=True),
        )
    except AgentRunModelAuthorityEndpointRejected:
        raise_http_error(422, "Exact model authorization selection was rejected.")
    except AgentRunModelAuthorityEndpointOutcomeUnknown:
        raise_http_error(
            503,
            "Exact model authorization outcome is unknown; inspect before another command.",
        )
    except AgentRunModelAuthorityEndpointUnavailable:
        raise_http_error(503, "Exact model authorization service is temporarily unavailable.")
    return model_authority_response(projection)


@router.delete(
    "/agent-runs/model-authority",
    response_model=AgentRunModelAuthorityResponse,
)
async def delete_agent_run_model_authority(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_local_http_authority(services, authorization)
    require_no_idempotency_key(request)
    selection = await parse_agent_run_model_authority_request(request)
    tool_aware = selection.execution_profile in {
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }
    if tool_aware and selection.grant_kind is None:
        raise_http_error(422, "A v2 authorization revoke requires one exact grant kind.")
    endpoint = require_model_authority_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.revoke,
            **selection.model_dump(exclude_none=True, exclude_defaults=True),
        )
    except AgentRunModelAuthorityEndpointRejected:
        raise_http_error(422, "Exact model authorization selection was rejected.")
    except AgentRunModelAuthorityEndpointOutcomeUnknown:
        raise_http_error(
            503,
            "Exact model authorization revoke outcome is unknown; inspect before another command.",
        )
    except AgentRunModelAuthorityEndpointUnavailable:
        raise_http_error(503, "Exact model authorization service is temporarily unavailable.")
    return model_authority_response(projection)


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

    try:
        projection = await run_in_threadpool(
            command.invoke,
            authority_scope=authority.authority_scope,
            idempotency_key=validated_idempotency_key,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            request_payload=invocation_request.request.model_dump(mode="json"),
        )
    except AgentRunCommandAdmissionPaused:
        raise_http_error(503, "Branespace is preparing an update. This run was not started.")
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


async def parse_agent_run_model_authority_request(
    request: Request,
) -> AgentRunModelAuthorityRequest:
    body = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_AGENT_RUN_AUTHORITY_REQUEST_BYTES,
        headers=NO_STORE_HEADERS,
    )
    try:
        selection = AgentRunModelAuthorityRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from None
    return normalize_agent_run_model_authority_selection(selection)


def require_agent_run_model_authority_query(
    request: Request,
) -> AgentRunModelAuthorityRequest:
    required_fields = (
        "agent_provider_id",
        "expected_agent_provider_plugin_id",
        "model_provider_id",
        "expected_model_provider_plugin_id",
        "model_id",
    )
    optional_fields = (
        "preset_id",
        "expected_preset_revision",
        "expected_compaction_scope_digest",
        "execution_profile",
        "conversation_authority_agent_provider_id",
        "expected_conversation_authority_agent_provider_plugin_id",
        "memory_mode",
        "memory_plugin_id",
        "memory_recall_provider_id",
        "memory_observe_provider_id",
        "memory_scope_id",
        "image_generation_provider_id",
        "image_generation_provider_plugin_id",
        "image_generation_model_id",
        "web_search_provider_id",
        "web_search_provider_plugin_id",
        "web_search_model_id",
    )
    fields = (*required_fields, *optional_fields)
    if any(key not in fields for key in request.query_params):
        raise_http_error(422, "Unsupported exact model authorization query parameter.")
    values: dict[str, str] = {}
    for field in required_fields:
        candidates = request.query_params.getlist(field)
        if len(candidates) != 1:
            raise_http_error(422, f"{field} must be supplied exactly once.")
        values[field] = candidates[0]
    for field in optional_fields:
        candidates = request.query_params.getlist(field)
        if len(candidates) > 1:
            raise_http_error(422, f"{field} may be supplied at most once.")
        if candidates:
            values[field] = candidates[0]
    try:
        selection = AgentRunModelAuthorityRequest.model_validate(values)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from None
    return normalize_agent_run_model_authority_selection(selection)


def normalize_agent_run_model_authority_selection(
    selection: AgentRunModelAuthorityRequest,
) -> AgentRunModelAuthorityRequest:
    values = {
        name: (
            None
            if value is None
            else require_unpadded_request_string(
                name,
                value,
                headers=NO_STORE_HEADERS,
            )
        )
        for name, value in selection.model_dump().items()
        if value is not None
    }
    return selection.model_copy(update=values)


def require_local_http_authority(
    services: HttpServices,
    authorization: list[str] | None,
) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(503, "Local HTTP command authority verifier was not configured.")
    if type(authorization) is not list or len(authorization) != 1:
        raise_http_error(401, "Exactly one Authorization header is required.")
    authorization_header = authorization[0]
    if type(authorization_header) is not str:
        raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        authority = verifier.verify(authorization_header=authorization_header)
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not authority.allowed:
        raise_http_error(401, authority.reason)
    if authority.authority_scope is None:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return authority.authority_scope


def require_model_authority_endpoint(
    services: HttpServices,
) -> AgentRunModelAuthorityEndpoint:
    endpoint = services.agent_run_model_authority_endpoint
    if endpoint is None:
        raise_http_error(503, "Exact model authorization service was not configured.")
    return endpoint


def require_no_idempotency_key(request: Request) -> None:
    if request.headers.getlist("idempotency-key"):
        raise_http_error(422, "Idempotency-Key is not accepted for exact model authorization.")


def model_authority_response(projection: AgentRunModelAuthorityProjection) -> JSONResponse:
    response = AgentRunModelAuthorityResponse.from_projection(projection)
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )


def status_code_for_projection(projection: AgentRunCommandProjection) -> int:
    if projection.result_state == "idempotency_conflict":
        return 409
    if projection.result_state == "duplicate_in_progress":
        return 202
    return 200
