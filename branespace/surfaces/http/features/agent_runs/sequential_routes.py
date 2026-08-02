from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agent_runs.sequential_contracts import (
    SequentialAgentRunsHttpEndpoint,
    SequentialRunCompositionOptionsProjection,
)
from branespace.surfaces.http.features.agent_runs.sequential_schemas import (
    SequentialRunCompositionOptionsResponse,
)
from branespace.surfaces.http.transport.request_validation import (
    require_unpadded_request_string,
)

router = APIRouter(prefix="/api/v1/agent-runs", tags=["agent-runs"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_AGENT_PROVIDER_ID_MAX_BYTES = 255


@router.get(
    "/sequential/composition-options",
    response_model=SequentialRunCompositionOptionsResponse,
)
async def get_sequential_run_composition_options(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    agent_provider_id = require_composition_options_query(request)
    endpoint = require_endpoint(services)
    try:
        projection = await endpoint.composition_options(
            authority_scope=authority_scope,
            agent_provider_id=agent_provider_id,
            memory_scope_candidates=(),
        )
        if (
            type(projection) is not SequentialRunCompositionOptionsProjection
            or projection.agent_provider_id != agent_provider_id
            or projection.memory_bound_options != ()
        ):
            raise TypeError
        response = SequentialRunCompositionOptionsResponse.from_projection(projection)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Sequential agent Run composition options are unavailable.")
    return JSONResponse(
        status_code=200,
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


def require_authority(services: HttpServices, authorization: list[str] | None) -> str:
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
        if type(authority) is not LocalHttpCommandAuthorityDecision:
            raise TypeError
        allowed = authority.allowed
        reason = authority.reason
        authority_scope = authority.authority_scope
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not allowed:
        raise_http_error(401, reason)
    if authority_scope is None:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return authority_scope


def require_composition_options_query(request: Request) -> str:
    items = request.query_params.multi_items()
    if (
        type(items) is not list
        or len(items) != 1
        or items[0][0] != "agent_provider_id"
        or type(items[0][1]) is not str
    ):
        raise_http_error(422, "Exactly one agent_provider_id query parameter is required.")
    value = require_unpadded_request_string(
        "agent_provider_id",
        items[0][1],
        headers=NO_STORE_HEADERS,
    )
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise_http_error(422, "agent_provider_id is invalid.")
    if not 1 <= len(encoded) <= _AGENT_PROVIDER_ID_MAX_BYTES or "\x00" in value:
        raise_http_error(422, "agent_provider_id is invalid.")
    return value


def require_endpoint(services: HttpServices) -> SequentialAgentRunsHttpEndpoint:
    endpoint = services.sequential_agent_runs_http_endpoint
    if endpoint is None:
        raise_http_error(503, "Sequential agent Run HTTP endpoint was not configured.")
    return endpoint


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )


__all__ = ("router",)
