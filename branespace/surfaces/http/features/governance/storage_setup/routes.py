from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import TypeAdapter, ValidationError
from starlette.background import BackgroundTask
from starlette.responses import JSONResponse

from branespace.surfaces.http.features.governance.storage_setup.contracts import (
    StorageSetupAuthority,
    StorageSetupServices,
)
from branespace.surfaces.http.features.governance.storage_setup.schemas import (
    ClosedModel,
    ContinueRequest,
    ContinueResponse,
    CreateRequest,
    EmptyRequest,
    HandoffRequest,
    IntentRequest,
    MaintenanceRequest,
    PrepareRequest,
    Snapshot,
    TestConnectionRequest,
)

NO_STORE = {"Cache-Control": "no-store"}
MAX_BODY_BYTES = 49_152
MAX_HANDOFF_BYTES = 4096
_SQLSERVER_DIAGNOSTICS = 'application/json; profile="branespace.storage-setup.sqlserver.v1"'
_STORAGE_DIAGNOSTICS = 'application/json; profile="branespace.storage-setup.diagnostics.v2"'
_INVALID = object()
router = APIRouter(prefix="/api/v1/storage-setup", tags=["storage-setup"])


async def get_storage_setup_services() -> StorageSetupServices:
    """Only the temporary app composition supplies this fixed dependency."""
    raise HTTPException(503, "setup_unavailable", headers=NO_STORE)


_SERVICES = Annotated[StorageSetupServices, Depends(get_storage_setup_services)]


def _response(value: dict, status: int = 200, *, background=None) -> JSONResponse:
    return JSONResponse(value, status_code=status, headers=NO_STORE, background=background)


def _error(code: str, status: int) -> JSONResponse:
    return _response({"error_code": code}, status)


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate JSON member.")
        value[key] = item
    return value


async def _body(request: Request, maximum: int):
    """Called only after header authority; no parser errors or inputs escape."""
    lengths = request.headers.getlist("content-length")
    if len(lengths) > 1 or (lengths and (not lengths[0].isascii() or not lengths[0].isdigit())):
        return _error("invalid_request", 400)
    if lengths and (len(lengths[0]) > 8 or int(lengths[0]) > maximum):
        return _error("request_too_large", 413)
    content_types = request.headers.getlist("content-type")
    if len(content_types) != 1 or content_types[0].split(";", 1)[0].strip() != "application/json":
        return _error("invalid_request", 400)
    if request.headers.getlist("content-encoding") not in ([], ["identity"]):
        return _error("invalid_request", 400)
    raw = bytearray()
    try:
        async for chunk in request.stream():
            if len(raw) + len(chunk) > maximum:
                return _error("request_too_large", 413)
            raw.extend(chunk)
        return json.loads(raw, object_pairs_hook=_unique_object)
    except Exception:
        # Raising from a decoder/validator can retain secret input in __context__.
        # Return a closed response instead, with no exception graph or logging.
        return _error("invalid_request", 400)
    finally:
        raw.clear()


def _validate(model, value):
    try:
        return TypeAdapter(model).validate_python(value)
    except ValidationError, ValueError, TypeError, RecursionError:
        return _INVALID


def _authorized(
    request: Request, authority: StorageSetupAuthority, *, renewal: bool = False
) -> bool:
    authorize = authority.authorize_renewal if renewal else authority.authorize
    return authorize(
        request.headers.getlist("authorization"),
        request.headers.getlist("origin"),
        request.headers.getlist("host"),
    )


async def _parse(
    request: Request, model, authority: StorageSetupAuthority, *, handoff=False, renewal=False
):
    accepted = (
        authority.check_transport(
            request.headers.getlist("origin"), request.headers.getlist("host")
        )
        if handoff
        else _authorized(request, authority, renewal=renewal)
    )
    if not accepted:
        return _error("setup_authority_required", 401)
    if request.scope.get("query_string"):
        return _error("invalid_request", 400)
    body = await _body(request, MAX_HANDOFF_BYTES if handoff or renewal else MAX_BODY_BYTES)
    if isinstance(body, JSONResponse):
        return body
    value = _validate(model, body)
    if value is _INVALID:
        return _error("invalid_request", 400)
    # A slow upload cannot extend authority or admit work after teardown.
    if not handoff and not _authorized(request, authority, renewal=renewal):
        return _error("setup_authority_required", 401)
    return value


def _snapshot(value, authority: StorageSetupAuthority, request: Request) -> JSONResponse:
    result = _validate(Snapshot, value)
    if result is _INVALID or result.generation_id != authority.generation_id:
        return _error("setup_unavailable", 503)
    payload = result.model_dump(mode="json", by_alias=True)
    accept = request.headers.getlist("accept")
    code = result.operation.error_code
    if accept != [_STORAGE_DIAGNOSTICS] and (
        code in {"postgresql_version_unsupported", "oracle_version_unsupported"}
        or (
            code in {"sqlserver_version_unsupported", "sqlserver_snapshot_isolation_required"}
            and accept != [_SQLSERVER_DIAGNOSTICS]
        )
    ):
        payload["operation"]["error_code"] = "target_unavailable"
    return _response(payload)


async def _dispatch(
    request: Request, operation: str, model: type[ClosedModel], services: StorageSetupServices
):
    body = await _parse(request, model, services.authority)
    if isinstance(body, JSONResponse):
        return body
    payload = body.model_dump(mode="json")
    try:
        # The owner dispatches a retained native worker and returns immediately.
        # There is no request-owned task, await or cancellation after admission.
        return _snapshot(services.owner.dispatch(operation, payload), services.authority, request)
    except Exception:
        return _error("setup_unavailable", 503)
    finally:
        if operation in {"create", "test-connection"}:
            # model_dump made a separate input mapping; the owner retains it
            # until native settlement. Release only the surface model's copy.
            body.passwords.clear()


@router.post("/authority-handoff")
async def handoff(request: Request, services: _SERVICES):
    body = await _parse(request, HandoffRequest, services.authority, handoff=True)
    if isinstance(body, JSONResponse):
        return body
    value = services.authority.redeem(
        body.handoff_code, request.headers.getlist("origin"), request.headers.getlist("host")
    )
    if value is None:
        return _error("setup_authority_required", 401)
    return _response(value)


@router.post("/authority-renew")
async def renew_authority(request: Request, services: _SERVICES):
    body = await _parse(request, EmptyRequest, services.authority, renewal=True)
    if isinstance(body, JSONResponse):
        return body
    value = services.authority.renew(
        request.headers.getlist("authorization"),
        request.headers.getlist("origin"),
        request.headers.getlist("host"),
    )
    if value is None:
        return _error("setup_authority_required", 401)
    return _response(value)


@router.post("/inspect")
async def inspect(request: Request, services: _SERVICES):
    body = await _parse(request, EmptyRequest, services.authority)
    if isinstance(body, JSONResponse):
        return body
    try:
        return _snapshot(services.owner.inspect(), services.authority, request)
    except Exception:
        return _error("setup_unavailable", 503)


@router.post("/prepare")
async def prepare(request: Request, services: _SERVICES):
    return await _dispatch(request, "prepare", PrepareRequest, services)


@router.post("/create")
async def create(request: Request, services: _SERVICES):
    return await _dispatch(request, "create", CreateRequest, services)


@router.post("/test-connection")
async def test_connection(request: Request, services: _SERVICES):
    return await _dispatch(request, "test-connection", TestConnectionRequest, services)


@router.post("/reconcile")
async def reconcile(request: Request, services: _SERVICES):
    return await _dispatch(request, "reconcile", IntentRequest, services)


@router.post("/cleanup")
async def cleanup(request: Request, services: _SERVICES):
    return await _dispatch(request, "cleanup", IntentRequest, services)


@router.post("/abandon")
async def abandon(request: Request, services: _SERVICES):
    return await _dispatch(request, "abandon", IntentRequest, services)


@router.post("/maintain")
async def maintain(request: Request, services: _SERVICES):
    return await _dispatch(request, "maintain", MaintenanceRequest, services)


def _finish_continue(services: StorageSetupServices) -> None:
    services.authority.close()
    if services.on_continue is not None:
        services.on_continue()


@router.post("/continue")
async def continue_setup(request: Request, services: _SERVICES):
    body = await _parse(request, ContinueRequest, services.authority)
    if isinstance(body, JSONResponse):
        return body
    if services.on_continue is None:
        return _error("setup_unavailable", 503)
    try:
        value = _validate(
            ContinueResponse, services.owner.request_continue(body.model_dump(mode="json"))
        )
        if value is _INVALID or value.generation_id != services.authority.generation_id:
            return _error("setup_unavailable", 503)
        return _response(
            value.model_dump(mode="json", by_alias=True),
            background=BackgroundTask(_finish_continue, services),
        )
    except Exception:
        return _error("setup_unavailable", 503)
