"""Read-only diagnostic projections and explicit process-local capture controls."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from pydantic import TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_run_composition_presets.routes import (
    NO_STORE_HEADERS,
    raise_http_error,
    require_authority,
    require_preset_id,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_schemas import (
    OpaqueId,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body
from branespace.surfaces.http.transport.trusted_shell_headers import (
    require_exact_presenter_session_id,
    require_shell_origin,
)

from .contracts import (
    AgentDebuggerNotFound,
    AgentDebuggerRejected,
    AgentDebuggerStale,
    AgentDebuggerUnavailable,
)
from .schemas import (
    AgentDebuggerCaptureRequest,
    AgentDebuggerCaptureResult,
    AgentDebuggerOverview,
    AgentDebuggerQuery,
    AgentDebuggerRequest,
)

router = APIRouter(prefix="/api/v1/agent-debugger/profiles", tags=["agent-debugger"])
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


@router.get("/{preset_id}", response_model=AgentDebuggerOverview)
async def inspect_profile(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter: Annotated[list[str] | None, Header(alias="Branespace-Presenter-Session-Id")] = None,
) -> JSONResponse:
    surface = _surface(services, authorization, origin, presenter, mutation=False)
    query = await _query(request)
    projection = await _call(
        _endpoint(services).inspect_profile,
        **surface,
        preset_id=require_preset_id(preset_id),
        **query.model_dump(),
    )
    return _response(AgentDebuggerOverview, projection)


@router.get("/{preset_id}/requests/{move_id}", response_model=AgentDebuggerRequest)
async def inspect_request(
    request: Request,
    preset_id: str,
    move_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter: Annotated[list[str] | None, Header(alias="Branespace-Presenter-Session-Id")] = None,
) -> JSONResponse:
    surface = _surface(services, authorization, origin, presenter, mutation=False)
    query = await _query(request)
    try:
        exact_move = TypeAdapter(OpaqueId).validate_python(move_id, strict=True)
    except ValidationError:
        raise_http_error(422, "Agent debugger model Move identity is invalid.")
    projection = await _call(
        _endpoint(services).inspect_request,
        **surface,
        preset_id=require_preset_id(preset_id),
        move_id=exact_move,
        **query.model_dump(),
    )
    return _response(AgentDebuggerRequest, projection)


@router.put("/{preset_id}/capture", response_model=AgentDebuggerCaptureResult)
async def set_capture(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter: Annotated[list[str] | None, Header(alias="Branespace-Presenter-Session-Id")] = None,
) -> JSONResponse:
    surface = _surface(services, authorization, origin, presenter, mutation=True)
    body = await _body(request, AgentDebuggerCaptureRequest)
    projection = await _call(
        _endpoint(services).set_capture,
        **surface,
        preset_id=require_preset_id(preset_id),
        **body.model_dump(),
    )
    return _response(AgentDebuggerCaptureResult, projection)


@router.post("/{preset_id}/clear", response_model=AgentDebuggerCaptureResult)
async def clear_capture(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter: Annotated[list[str] | None, Header(alias="Branespace-Presenter-Session-Id")] = None,
) -> JSONResponse:
    surface = _surface(services, authorization, origin, presenter, mutation=True)
    body = await _body(request, AgentDebuggerQuery)
    projection = await _call(
        _endpoint(services).clear_capture,
        **surface,
        preset_id=require_preset_id(preset_id),
        **body.model_dump(),
    )
    return _response(AgentDebuggerCaptureResult, projection)


def _surface(services, authorization, origin, presenter, *, mutation):
    return {
        "authority_scope": require_authority(services, authorization),
        "shell_origin": require_shell_origin(origin, required=mutation),
        "presenter_session_id": require_exact_presenter_session_id(presenter),
    }


def _endpoint(services):
    if services.agent_debugger_endpoint is None:
        raise_http_error(503, "Agent debugger is unavailable.")
    return services.agent_debugger_endpoint


async def _call(operation, **values):
    try:
        return await run_in_threadpool(operation, **values)
    except AgentDebuggerStale:
        raise_http_error(409, "Agent Profile revision changed; refresh first.")
    except AgentDebuggerNotFound:
        raise_http_error(404, "Agent debugger selection was not found.")
    except AgentDebuggerRejected:
        raise_http_error(422, "Agent debugger request was rejected.")
    except AgentDebuggerUnavailable:
        raise_http_error(503, "Agent debugger is unavailable.")
    except Exception:
        # Diagnostics must never reflect private request text through an exception.
        raise_http_error(503, "Agent debugger is unavailable.")


async def _query(request):
    async for chunk in request.stream():
        if chunk:
            raise_http_error(422, "Agent debugger reads do not accept a body.")
    pairs = list(request.query_params.multi_items())
    if len(pairs) != len(dict(pairs)):
        raise_http_error(422, "Duplicate Agent debugger query parameter.")
    return _validate(AgentDebuggerQuery, dict(pairs))


async def _body(request, schema):
    if request.query_params or request.headers.getlist("idempotency-key"):
        raise_http_error(422, "Agent debugger controls do not accept query or idempotency keys.")
    value = await parse_bounded_json_body(
        request,
        maximum_bytes=4096,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    return _validate(schema, value)


def _validate(schema, value):
    try:
        return schema.model_validate(value)
    except ValidationError:
        raise_http_error(422, "Agent debugger request is invalid.")


def _response(schema, projection):
    try:
        response = JSONResponse(
            content=schema.model_validate(projection).model_dump(mode="json"),
            headers=NO_STORE_HEADERS,
        )
        if len(response.body) > MAX_RESPONSE_BYTES:
            raise ValueError("Diagnostic response exceeds its bound.")
    except ValidationError, ValueError, TypeError, RecursionError:
        raise_http_error(503, "Agent debugger response is unavailable.")
    return response
