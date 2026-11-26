"""Strict authenticated pending-input commands and recoverable snapshots."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    CanonicalUuid,
    StrictSchema,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body
from branespace.surfaces.http.transport.trusted_shell_headers import (
    require_exact_presenter_session_id,
    require_shell_origin,
)

from .function_tool_schemas import FunctionToolTurnSubmitRequest
from .routes import NO_STORE_HEADERS, raise_error, require_authority
from .routing_schemas import RoutingTurnSubmitRequest
from .schemas import AgentSessionTurnSubmitRequest

router = APIRouter(prefix="/api/v1/agent-sessions", tags=["conversation-inputs"])


class Enqueue(StrictSchema):
    input_id: CanonicalUuid
    mode: Literal["queue", "steer"]
    family: Literal["ordinary", "function_tools", "routing", "steer"]
    submission: dict[str, Any]
    target_turn_id: CanonicalUuid | None = None


class Steering(StrictSchema):
    text: str = Field(min_length=1, max_length=16_384)


class Edit(StrictSchema):
    revision: int = Field(ge=1)
    action: Literal["edit", "remove", "earlier", "later"]
    text: str | None = Field(default=None, max_length=16_384)


class Control(StrictSchema):
    revision: int = Field(ge=0)
    paused: bool


async def _controls(request, services, session_id, *, joined_snapshot=False):
    authority = require_authority(services, request.headers.getlist("Authorization") or None)
    if request.query_params:
        raise_error(422, "Query parameters are not supported.")
    from uuid import UUID

    try:
        if str(UUID(session_id)) != session_id:
            raise ValueError
    except ValueError:
        raise_error(422, "Invalid conversation identity.")
    endpoint = services.pending_input_endpoint
    if endpoint is None:
        raise_error(503, "Conversation input controls are unavailable.")
    surface = dict(
        authority_scope=authority,
        shell_origin=require_shell_origin(
            request.headers.getlist("Origin") or None, required=request.method != "GET"
        ),
        presenter_session_id=require_exact_presenter_session_id(
            request.headers.getlist("Branespace-Presenter-Session-Id") or None
        ),
    )
    if not joined_snapshot:
        surface = await _call(endpoint.require_surface, **surface)
    return endpoint, surface


async def _body(request, schema):
    raw = await parse_bounded_json_body(request, maximum_bytes=2_000_000, headers=NO_STORE_HEADERS)
    try:
        return schema.model_validate(raw)
    except ValidationError:
        raise_error(422, "Invalid pending-input command.")


async def _call(callback, **kwargs):
    try:
        return await run_in_threadpool(callback, **kwargs)
    except PendingInputConflict as error:
        raise_error(409, str(error))
    except Exception:
        raise_error(503, "Pending-input state is unavailable. Inspect the queue before retrying.")


@router.get("/{session_id}/inputs")
async def snapshot(
    session_id: str, request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _controls(request, services, session_id, joined_snapshot=True)
    return JSONResponse(
        await _call(endpoint.snapshot, session_id=session_id, surface=surface),
        headers=NO_STORE_HEADERS,
    )


@router.post("/{session_id}/inputs")
async def enqueue(
    session_id: str, request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _controls(request, services, session_id)
    body = await _body(request, Enqueue)
    if (body.mode == "steer") != (body.family == "steer"):
        raise_error(422, "Input mode and submission family do not match.")
    schemas = dict(
        ordinary=AgentSessionTurnSubmitRequest,
        function_tools=FunctionToolTurnSubmitRequest,
        routing=RoutingTurnSubmitRequest,
        steer=Steering,
    )
    try:
        submission = (
            schemas[body.family]
            .model_validate(body.submission)
            .model_dump(by_alias=True, exclude_unset=True)
        )
    except ValidationError:
        raise_error(422, "Invalid captured submission.")
    result = await _call(
        endpoint.enqueue,
        session_id=session_id,
        input_id=body.input_id,
        mode=body.mode,
        family=body.family,
        submission=submission,
        target_turn_id=body.target_turn_id,
        surface=surface,
    )
    return JSONResponse(result, status_code=202, headers=NO_STORE_HEADERS)


@router.post("/{session_id}/inputs/control")
async def control(
    session_id: str, request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _controls(request, services, session_id)
    body = await _body(request, Control)
    result = await _call(
        endpoint.control, session_id=session_id, surface=surface, **body.model_dump()
    )
    return JSONResponse(result, headers=NO_STORE_HEADERS)


@router.post("/{session_id}/inputs/{input_id}")
async def edit(
    session_id: str,
    input_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
):
    endpoint, _ = await _controls(request, services, session_id)
    body = await _body(request, Edit)
    result = await _call(
        endpoint.edit, session_id=session_id, input_id=input_id, **body.model_dump()
    )
    return JSONResponse(result, headers=NO_STORE_HEADERS)
