"""No request body is inspected before current local operator authentication."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from branespace.kernel.domain.agents.scheduling.contract import recurrence
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict, identity
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    CanonicalUuid,
    StrictSchema,
)
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_schemas import (
    FunctionToolTurnSubmitRequest,
)
from branespace.surfaces.http.features.agents.agent_sessions.routes import (
    NO_STORE_HEADERS,
    raise_error,
    require_authority,
)
from branespace.surfaces.http.features.agents.agent_sessions.routing_schemas import (
    RoutingTurnSubmitRequest,
)
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionTurnSubmitRequest,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body
from branespace.surfaces.http.transport.trusted_shell_headers import (
    require_exact_presenter_session_id,
    require_shell_origin,
)

router = APIRouter(prefix="/api/v1/scheduled-tasks", tags=["scheduled-tasks"])


class Definition(StrictSchema):
    title: str = Field(min_length=1, max_length=160)
    provider_id: str = Field(min_length=1, max_length=255)
    rule: dict[str, Any]
    conversation_mode: Literal["new", "reuse"] = "new"
    family: Literal["ordinary", "function_tools", "routing"]
    submission: dict[str, Any]


class Save(StrictSchema):
    schedule_id: CanonicalUuid
    expected_revision: int = Field(ge=0)
    definition: Definition
    active: bool = True


class Control(StrictSchema):
    expected_revision: int = Field(ge=1)
    action: Literal["pause", "resume", "delete"]


async def _call(method, **kwargs):
    try:
        return await run_in_threadpool(method, **kwargs)
    except ScheduleConflict as error:
        raise_error(409, str(error))
    except Exception:
        raise_error(503, "Scheduling is unavailable. Refresh to inspect the current state.")


async def _endpoint(request, services):
    authority = require_authority(services, request.headers.getlist("Authorization") or None)
    if request.query_params:
        raise_error(422, "Query parameters are not supported.")
    endpoint = services.scheduler_endpoint
    if endpoint is None:
        raise_error(503, "Scheduling is unavailable.")
    await _call(
        endpoint.require_surface,
        authority_scope=authority,
        shell_origin=require_shell_origin(
            request.headers.getlist("Origin") or None, required=request.method != "GET"
        ),
        presenter_session_id=require_exact_presenter_session_id(
            request.headers.getlist("Branespace-Presenter-Session-Id") or None
        ),
    )
    return endpoint


async def _body(request, schema):
    raw = await parse_bounded_json_body(request, maximum_bytes=65_536, headers=NO_STORE_HEADERS)
    try:
        return schema.model_validate(raw)
    except ValidationError:
        raise_error(422, "Invalid scheduled-task command.")


@router.get("")
async def snapshot(request: Request, services: Annotated[HttpServices, Depends(get_http_services)]):
    endpoint = await _endpoint(request, services)
    return JSONResponse(await _call(endpoint.snapshot), headers=NO_STORE_HEADERS)


@router.post("")
async def save(request: Request, services: Annotated[HttpServices, Depends(get_http_services)]):
    endpoint = await _endpoint(request, services)
    body = await _body(request, Save)
    schemas = dict(
        ordinary=AgentSessionTurnSubmitRequest,
        function_tools=FunctionToolTurnSubmitRequest,
        routing=RoutingTurnSubmitRequest,
    )
    try:
        recurrence(body.definition.rule)
        submission = (
            schemas[body.definition.family]
            .model_validate(body.definition.submission)
            .model_dump(exclude_none=True, by_alias=True)
        )
    except ValidationError, ValueError, TypeError:
        raise_error(422, "Invalid scheduled Profile or instructions.")
    definition = body.definition.model_dump() | {"submission": submission}
    return JSONResponse(
        await _call(
            endpoint.save,
            schedule_id=body.schedule_id,
            expected_revision=body.expected_revision,
            definition=definition,
            active=body.active,
        ),
        headers=NO_STORE_HEADERS,
    )


@router.post("/{schedule_id}/control")
async def control(
    schedule_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
):
    endpoint = await _endpoint(request, services)
    try:
        identity(schedule_id)
    except ValueError:
        raise_error(422, "Invalid task identity.")
    body = await _body(request, Control)
    return JSONResponse(
        await _call(endpoint.control, schedule_id=schedule_id, **body.model_dump()),
        headers=NO_STORE_HEADERS,
    )


@router.get("/presentation/{session_id}/{turn_id}")
async def presentation(
    session_id: str,
    turn_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
):
    endpoint = await _endpoint(request, services)
    try:
        identity(session_id)
        identity(turn_id)
    except ValueError:
        raise_error(422, "Invalid conversation identity.")
    return JSONResponse(
        await _call(endpoint.claim_presentation, session_id=session_id, turn_id=turn_id),
        headers=NO_STORE_HEADERS,
    )
