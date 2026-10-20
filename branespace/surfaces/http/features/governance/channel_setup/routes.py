from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.channel_setup.contracts import (
    ChannelSetupEndpoint,
    ChannelSetupEndpointConflict,
    ChannelSetupEndpointInvalid,
    ChannelSetupEndpointUnavailable,
)
from branespace.surfaces.http.features.governance.channel_setup.schemas import (
    ChannelSetupCommandRequest,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

router = APIRouter(prefix="/api/v1/channels/setup", tags=["channel-setup"])
NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_REQUEST_BYTES = 64 * 1_024
MAX_RESPONSE_BYTES = 1_024 * 1_024


@router.get("/catalog")
async def get_channel_setup_catalog(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    try:
        result = await run_in_threadpool(require_endpoint(services).catalog)
    except ChannelSetupEndpointUnavailable:
        raise_http_error(503, "Channel setup is unavailable.")
    return bounded_response(result)


@router.post("/command")
async def post_channel_setup_command(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    if (
        type(origin) is not list
        or len(origin) != 1
        or not origin[0]
        or origin[0] != origin[0].strip()
        or len(origin[0]) > 2_048
    ):
        raise_http_error(401, "Exactly one Origin header is required.")
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_REQUEST_BYTES,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        body = ChannelSetupCommandRequest.model_validate(payload)
    except ValidationError:
        raise_http_error(422, "Channel setup request is invalid.")
    try:
        result = await run_in_threadpool(
            require_endpoint(services).command,
            operation=body.operation,
            action_id=body.action_id,
            plugin_id=body.plugin_id,
            route_id=body.route_id,
            payload=body.payload,
            authority_scope=authority_scope,
            presenter_session_id=body.presenter_session_id,
            request_origin=origin[0],
        )
    except ChannelSetupEndpointInvalid:
        raise_http_error(422, "Channel setup request is invalid.")
    except ChannelSetupEndpointConflict:
        raise_http_error(409, "Channel setup changed. Refresh and review the current state.")
    except ChannelSetupEndpointUnavailable:
        raise_http_error(
            503, "Channel setup is unavailable. Inspect before trying an action again."
        )
    return bounded_response(result)


def require_authority(services: HttpServices, authorization: list[str] | None) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(503, "Local HTTP command authority verifier was not configured.")
    if type(authorization) is not list or len(authorization) != 1:
        raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        decision = verifier.verify(authorization_header=authorization[0])
        if type(decision) is not LocalHttpCommandAuthorityDecision:
            raise TypeError
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not decision.allowed:
        raise_http_error(401, "Local HTTP command authority is required.")
    if decision.authority_scope is None:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return decision.authority_scope


def require_endpoint(services: HttpServices) -> ChannelSetupEndpoint:
    endpoint = services.channel_setup_endpoint
    if endpoint is None:
        raise_http_error(503, "Channel setup service was not configured.")
    return endpoint


def bounded_response(result: Mapping[str, object]) -> JSONResponse:
    try:
        response = JSONResponse(content=dict(result), headers=NO_STORE_HEADERS)
    except TypeError, ValueError, OverflowError, RecursionError:
        raise_http_error(503, "Channel setup is unavailable.")
    if len(response.body) > MAX_RESPONSE_BYTES:
        raise_http_error(503, "Channel setup is unavailable.")
    return response


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(status_code=status_code, detail=detail, headers=NO_STORE_HEADERS)
