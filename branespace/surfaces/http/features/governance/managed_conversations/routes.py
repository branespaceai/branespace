"""Protected local access; no fallback to personal conversations or anonymous HTTP."""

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

from .contracts import LocalManagedConversationError
from .schemas import (
    CreateRequest,
    EmptyRequest,
    HistoryRequest,
    MetadataInspectionRequest,
    PresetsRequest,
    QueryRequest,
    RenameRequest,
    SendRequest,
    canonical_uuid,
)

router = APIRouter(
    prefix="/api/v1/managed/contexts/{context_id}/conversations",
    tags=["local-managed-conversations"],
)
_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_AUTH = Annotated[list[str] | None, Header(alias="Authorization")]
_SERVICES = Annotated[HttpServices, Depends(get_http_services)]


def _endpoint(request, services, authorization, *identities):
    require_authority(services, authorization)
    origin = require_shell_origin(request.headers.getlist("origin"), required=True)
    endpoint = services.managed_conversation_endpoint
    if endpoint is None or not endpoint.accepts_origin(origin):
        raise HTTPException(401, "Trusted Shell authority is required.", headers=_HEADERS)
    if request.query_params or request.headers.getlist("idempotency-key"):
        raise HTTPException(422, "Unsupported request selectors.", headers=_HEADERS)
    try:
        for value in identities:
            canonical_uuid(value)
    except ValueError, TypeError:
        raise HTTPException(422, "Invalid managed identity.", headers=_HEADERS) from None
    return endpoint


async def _body(request, schema):
    if request.headers.getlist("content-type") != ["application/json"]:
        raise HTTPException(422, "JSON is required.", headers=_HEADERS)
    try:
        value = await parse_bounded_json_body(
            request, maximum_bytes=65536, reject_duplicate_keys=True, headers=_HEADERS
        )
        return schema.model_validate(value).model_dump()
    except ValueError, TypeError:
        raise HTTPException(422, "Invalid managed request.", headers=_HEADERS) from None


def _failure(error):
    code = error.code if isinstance(error, LocalManagedConversationError) else "unavailable"
    statuses = {
        "authentication_required": 401,
        "authentication_required_before_send": 401,
        "outcome_unknown": 409,
        "inspection_required": 409,
        "busy": 409,
        "unavailable": 503,
    }
    if code not in statuses:
        code = "unavailable"
    raise HTTPException(statuses[code], "managed_conversation." + code, headers=_HEADERS) from None


@router.post("/query")
@router.post("/create")
async def collection(
    context_id: str, request: Request, services: _SERVICES, authorization: _AUTH = None
):
    endpoint = _endpoint(request, services, authorization, context_id)
    creating = request.url.path.endswith("/create")
    values = await _body(request, CreateRequest if creating else QueryRequest)
    try:
        operation = endpoint.create if creating else endpoint.query
        return JSONResponse(await operation(context_id=context_id, **values), headers=_HEADERS)
    except Exception as error:
        _failure(error)


@router.post("/presets/query")
async def presets(
    context_id: str, request: Request, services: _SERVICES, authorization: _AUTH = None
):
    endpoint = _endpoint(request, services, authorization, context_id)
    values = await _body(request, PresetsRequest)
    try:
        return JSONResponse(
            await endpoint.presets(context_id=context_id, **values), headers=_HEADERS
        )
    except Exception as error:
        _failure(error)


@router.post("/operations/{operation_id}/inspect")
async def inspect_operation(
    context_id: str,
    operation_id: str,
    request: Request,
    services: _SERVICES,
    authorization: _AUTH = None,
):
    endpoint = _endpoint(request, services, authorization, context_id, operation_id)
    await _body(request, EmptyRequest)
    try:
        return JSONResponse(
            await endpoint.inspect_operation(context_id=context_id, operation_id=operation_id),
            headers=_HEADERS,
        )
    except Exception as error:
        _failure(error)


@router.post("/metadata-operations/{operation_id}/inspect")
async def inspect_metadata_operation(
    context_id: str,
    operation_id: str,
    request: Request,
    services: _SERVICES,
    authorization: _AUTH = None,
):
    endpoint = _endpoint(request, services, authorization, context_id, operation_id)
    values = await _body(request, MetadataInspectionRequest)
    try:
        return JSONResponse(
            await endpoint.inspect_metadata_operation(
                context_id=context_id, operation_id=operation_id, **values
            ),
            headers=_HEADERS,
        )
    except Exception as error:
        _failure(error)


@router.post("/{conversation_id}/history")
@router.post("/{conversation_id}/rename")
@router.post("/{conversation_id}/archive")
@router.post("/{conversation_id}/restore")
@router.post("/{conversation_id}/delete")
async def managed_operation(
    context_id: str,
    conversation_id: str,
    request: Request,
    services: _SERVICES,
    authorization: _AUTH = None,
):
    endpoint = _endpoint(request, services, authorization, context_id, conversation_id)
    action = request.url.path.rsplit("/", 1)[-1]
    operations = {
        "history": (endpoint.history, HistoryRequest),
        "rename": (endpoint.rename, RenameRequest),
        "archive": (endpoint.archive, CreateRequest),
        "restore": (endpoint.restore, CreateRequest),
        "delete": (endpoint.delete, CreateRequest),
    }
    operation, schema = operations[action]
    values = await _body(request, schema)
    try:
        return JSONResponse(
            await operation(context_id=context_id, conversation_id=conversation_id, **values),
            headers=_HEADERS,
        )
    except Exception as error:
        _failure(error)


@router.post("/{conversation_id}/inspect")
@router.post("/{conversation_id}/turns")
async def conversation(
    context_id: str,
    conversation_id: str,
    request: Request,
    services: _SERVICES,
    authorization: _AUTH = None,
):
    endpoint = _endpoint(request, services, authorization, context_id, conversation_id)
    sending = request.url.path.endswith("/turns")
    values = await _body(request, SendRequest if sending else EmptyRequest)
    try:
        operation = endpoint.send if sending else endpoint.get
        return JSONResponse(
            await operation(context_id=context_id, conversation_id=conversation_id, **values),
            headers=_HEADERS,
        )
    except Exception as error:
        _failure(error)
