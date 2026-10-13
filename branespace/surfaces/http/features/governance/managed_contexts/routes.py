"""Fixed local routes: verify authority before parsing configuration or touching a home."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from starlette.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.local_access.presenter_routes import (
    require_authority,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body
from branespace.surfaces.http.transport.trusted_shell_headers import require_shell_origin

from .contracts import ManagedContextEndpointError
from .schemas import (
    EmptyRequest,
    LeaveRequest,
    ReviewRequest,
    SessionStartRequest,
    StartRequest,
    canonical_uuid,
)

router = APIRouter(prefix="/api/v1/identity/contexts", tags=["local-managed-contexts"])
_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_AUTH = Annotated[list[str] | None, Header(alias="Authorization")]
_SERVICES = Annotated[HttpServices, Depends(get_http_services)]


def _endpoint(request, services, authorization):
    require_authority(services, authorization)
    origin = require_shell_origin(request.headers.getlist("origin"), required=True)
    endpoint = services.managed_context_endpoint
    if endpoint is None:
        raise HTTPException(503, "managed_context.identity_unavailable", headers=_HEADERS)
    if not endpoint.accepts_origin(origin):
        raise HTTPException(401, "Trusted Shell context authority is required.", headers=_HEADERS)
    if request.query_params or request.headers.getlist("idempotency-key"):
        raise HTTPException(422, "Context request has unsupported selectors.", headers=_HEADERS)
    return endpoint


async def _body(request, schema):
    if request.headers.getlist("content-type") != ["application/json"]:
        raise HTTPException(422, "Context request must be JSON.", headers=_HEADERS)
    try:
        value = await parse_bounded_json_body(
            request, maximum_bytes=32768, reject_duplicate_keys=True, headers=_HEADERS
        )
        return schema.model_validate(value).model_dump(exclude_none=True)
    except ValueError, TypeError:
        raise HTTPException(422, "Context request is invalid.", headers=_HEADERS) from None


def _identity(value):
    try:
        return canonical_uuid(value)
    except ValueError:
        raise HTTPException(422, "Context identity is invalid.", headers=_HEADERS) from None


def _failure(error):
    code = error.code if isinstance(error, ManagedContextEndpointError) else "unavailable"
    status = 409 if code == "outcome_unknown" else 422 if code == "invalid_configuration" else 503
    raise HTTPException(status, "managed_context." + code, headers=_HEADERS) from None


@router.post("/query")
async def list_contexts(request: Request, services: _SERVICES, authorization: _AUTH = None):
    endpoint = _endpoint(request, services, authorization)
    await _body(request, EmptyRequest)
    try:
        return JSONResponse(await endpoint.list_contexts(), headers=_HEADERS)
    except Exception as error:
        _failure(error)


@router.post("/review")
async def review(request: Request, services: _SERVICES, authorization: _AUTH = None):
    endpoint = _endpoint(request, services, authorization)
    values = await _body(request, ReviewRequest)
    try:
        return JSONResponse(endpoint.review(**values), headers=_HEADERS)
    except Exception as error:
        _failure(error)


@router.post("/attempts")
async def start(request: Request, services: _SERVICES, authorization: _AUTH = None):
    endpoint = _endpoint(request, services, authorization)
    values = await _body(request, StartRequest)
    try:
        return JSONResponse(await endpoint.start(**values), status_code=202, headers=_HEADERS)
    except Exception as error:
        _failure(error)


@router.post("/attempts/{attempt_id}/inspect")
async def inspect(
    attempt_id: str, request: Request, services: _SERVICES, authorization: _AUTH = None
):
    endpoint = _endpoint(request, services, authorization)
    _identity(attempt_id)
    await _body(request, EmptyRequest)
    try:
        return JSONResponse(endpoint.inspect(attempt_id=attempt_id), headers=_HEADERS)
    except Exception as error:
        _failure(error)


@router.post("/attempts/{attempt_id}/complete")
@router.post("/attempts/{attempt_id}/cancel")
async def decide(
    attempt_id: str, request: Request, services: _SERVICES, authorization: _AUTH = None
):
    endpoint = _endpoint(request, services, authorization)
    _identity(attempt_id)
    await _body(request, EmptyRequest)
    command = endpoint.complete if request.url.path.endswith("/complete") else endpoint.cancel
    try:
        return JSONResponse(await command(attempt_id=attempt_id), headers=_HEADERS)
    except Exception as error:
        _failure(error)


@router.post("/{context_id}/leave")
async def leave(
    context_id: str, request: Request, services: _SERVICES, authorization: _AUTH = None
):
    endpoint = _endpoint(request, services, authorization)
    _identity(context_id)
    values = await _body(request, LeaveRequest)
    try:
        return JSONResponse(await endpoint.leave(context_id=context_id, **values), headers=_HEADERS)
    except Exception as error:
        _failure(error)


@router.post("/{context_id}/session/start")
async def session_start(
    context_id: str, request: Request, services: _SERVICES, authorization: _AUTH = None
):
    endpoint = _endpoint(request, services, authorization)
    _identity(context_id)
    values = await _body(request, SessionStartRequest)
    try:
        return JSONResponse(
            await endpoint.session_start(context_id=context_id, **values),
            status_code=202,
            headers=_HEADERS,
        )
    except Exception as error:
        _failure(error)


@router.post("/{context_id}/session/query")
@router.post("/{context_id}/session/end")
async def session_state(
    context_id: str, request: Request, services: _SERVICES, authorization: _AUTH = None
):
    endpoint = _endpoint(request, services, authorization)
    _identity(context_id)
    await _body(request, EmptyRequest)
    command = endpoint.session_end if request.url.path.endswith("/end") else endpoint.session_state
    try:
        return JSONResponse(await command(context_id=context_id), headers=_HEADERS)
    except Exception as error:
        _failure(error)


@router.post("/session/attempts/{attempt_id}/inspect")
async def session_inspect(
    attempt_id: str, request: Request, services: _SERVICES, authorization: _AUTH = None
):
    endpoint = _endpoint(request, services, authorization)
    _identity(attempt_id)
    await _body(request, EmptyRequest)
    try:
        return JSONResponse(endpoint.session_inspect(attempt_id=attempt_id), headers=_HEADERS)
    except Exception as error:
        _failure(error)


@router.post("/session/attempts/{attempt_id}/complete")
@router.post("/session/attempts/{attempt_id}/cancel")
async def session_decide(
    attempt_id: str, request: Request, services: _SERVICES, authorization: _AUTH = None
):
    endpoint = _endpoint(request, services, authorization)
    _identity(attempt_id)
    await _body(request, EmptyRequest)
    command = (
        endpoint.session_complete
        if request.url.path.endswith("/complete")
        else endpoint.session_cancel
    )
    try:
        return JSONResponse(await command(attempt_id=attempt_id), headers=_HEADERS)
    except Exception as error:
        _failure(error)
