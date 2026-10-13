"""Local human controls only; no browser promotion or executor authority."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from starlette.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.local_access.presenter_routes import (
    require_authority,
)
from branespace.surfaces.http.features.governance.managed_conversations.contracts import (
    LocalManagedConversationError,
)
from branespace.surfaces.http.features.governance.managed_conversations.schemas import (
    EmptyRequest,
    canonical_uuid,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body
from branespace.surfaces.http.transport.trusted_shell_headers import require_shell_origin

from .schemas import (
    ControlRequest,
    EditRequest,
    EnqueueRequest,
    RecipientRequest,
    ReorderRequest,
    RevisionRequest,
)

router = APIRouter(
    prefix="/api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/inputs",
    tags=["local-managed-queue"],
)
_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_AUTH = Annotated[list[str] | None, Header(alias="Authorization")]
_SERVICES = Annotated[HttpServices, Depends(get_http_services)]


def _endpoint(request, services, authorization, *identities):
    require_authority(services, authorization)
    origin = require_shell_origin(request.headers.getlist("origin"), required=True)
    endpoint = services.managed_queue_endpoint
    if endpoint is None:
        raise HTTPException(503, "managed_conversation.unavailable", headers=_HEADERS)
    if not endpoint.accepts_origin(origin):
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
        raise HTTPException(422, "Invalid managed queue request.", headers=_HEADERS) from None


def _failure(error):
    code = error.code if isinstance(error, LocalManagedConversationError) else "unavailable"
    statuses = {
        "authentication_required": 401,
        "outcome_unknown": 409,
        "inspection_required": 409,
        "busy": 409,
        "conflict": 409,
        "unavailable": 503,
    }
    if code not in statuses:
        code = "unavailable"
    raise HTTPException(statuses[code], "managed_conversation." + code, headers=_HEADERS) from None


@router.post("/query")
@router.post("/enqueue")
@router.post("/control")
@router.post("/recipient")
async def queue(
    context_id: str,
    conversation_id: str,
    request: Request,
    services: _SERVICES,
    authorization: _AUTH = None,
):
    endpoint = _endpoint(request, services, authorization, context_id, conversation_id)
    action = request.url.path.rsplit("/", 1)[-1]
    operation, schema = {
        "query": (endpoint.query, EmptyRequest),
        "enqueue": (endpoint.enqueue, EnqueueRequest),
        "control": (endpoint.control, ControlRequest),
        "recipient": (endpoint.recipient, RecipientRequest),
    }[action]
    values = await _body(request, schema)
    try:
        return JSONResponse(
            await operation(context_id=context_id, conversation_id=conversation_id, **values),
            headers=_HEADERS,
        )
    except Exception as error:
        _failure(error)


@router.post("/{input_id}/inspect")
@router.post("/{input_id}/edit")
@router.post("/{input_id}/reorder")
@router.post("/{input_id}/remove")
async def item(
    context_id: str,
    conversation_id: str,
    input_id: str,
    request: Request,
    services: _SERVICES,
    authorization: _AUTH = None,
):
    endpoint = _endpoint(request, services, authorization, context_id, conversation_id, input_id)
    action = request.url.path.rsplit("/", 1)[-1]
    operation, schema = {
        "inspect": (endpoint.detail, EmptyRequest),
        "edit": (endpoint.edit, EditRequest),
        "reorder": (endpoint.reorder, ReorderRequest),
        "remove": (endpoint.remove, RevisionRequest),
    }[action]
    values = await _body(request, schema)
    try:
        return JSONResponse(
            await operation(
                context_id=context_id, conversation_id=conversation_id, input_id=input_id, **values
            ),
            headers=_HEADERS,
        )
    except Exception as error:
        _failure(error)
