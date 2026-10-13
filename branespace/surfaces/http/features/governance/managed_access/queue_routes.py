"""Bounded private pending-input surface; node credentials never enter the body."""

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import JSONResponse

from branespace.surfaces.http.features.governance.managed_access.routes import (
    NO_STORE,
    _authority,
    _error,
    _invoke,
    _query,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

router = APIRouter(prefix="/api/managed/v1/conversations", tags=["managed-conversation-inputs"])


async def _call(request, method, conversation_id, *, input_id=None, mutation=False, **selectors):
    authority = _authority(request)
    _query(request, set())
    arguments = {"conversation_id": conversation_id, **authority, **selectors}
    if input_id is not None:
        arguments["input_id"] = input_id
    headers = request.headers.getlist("Branespace-Node-Authorization")
    requires_node = method in {"enqueue", "promote", "hold"}
    if requires_node or headers:
        if method not in {"enqueue", "promote", "hold", "control"}:
            _error("invalid_request")
        if len(headers) != 1 or len(headers[0]) != 91:
            _error("authentication_required")
        arguments["node_authorization"] = headers[0]
    if mutation:
        try:
            arguments["payload"] = await parse_bounded_json_body(
                request, maximum_bytes=131_072, reject_duplicate_keys=True, headers=NO_STORE
            )
        except HTTPException as exc:
            raise HTTPException(exc.status_code, "invalid_request", headers=NO_STORE) from None
    endpoint = request.app.state.managed_input_endpoint
    value = await _invoke(getattr(endpoint, method), **arguments)
    return JSONResponse(value, headers=NO_STORE)


@router.get("/{conversation_id}/inputs")
async def list_inputs(request: Request, conversation_id: str):
    return await _call(request, "list", conversation_id)


@router.post("/{conversation_id}/inputs")
async def enqueue(request: Request, conversation_id: str):
    return await _call(request, "enqueue", conversation_id, mutation=True)


@router.post("/{conversation_id}/inputs/control")
async def control(request: Request, conversation_id: str):
    return await _call(request, "control", conversation_id, mutation=True)


@router.get("/{conversation_id}/inputs/{input_id}")
async def detail(request: Request, conversation_id: str, input_id: str):
    return await _call(request, "detail", conversation_id, input_id=input_id)


@router.get("/{conversation_id}/inputs/recipient/{preset_id}/{preset_revision}")
async def recipient(request: Request, conversation_id: str, preset_id: str, preset_revision: str):
    return await _call(
        request, "recipient", conversation_id, preset_id=preset_id, preset_revision=preset_revision
    )


@router.post("/{conversation_id}/inputs/{input_id}/edit")
async def edit(request: Request, conversation_id: str, input_id: str):
    return await _call(request, "edit", conversation_id, input_id=input_id, mutation=True)


@router.post("/{conversation_id}/inputs/{input_id}/reorder")
async def reorder(request: Request, conversation_id: str, input_id: str):
    return await _call(request, "reorder", conversation_id, input_id=input_id, mutation=True)


@router.post("/{conversation_id}/inputs/{input_id}/remove")
async def remove(request: Request, conversation_id: str, input_id: str):
    return await _call(request, "remove", conversation_id, input_id=input_id, mutation=True)


@router.post("/{conversation_id}/inputs/{input_id}/hold")
async def hold(request: Request, conversation_id: str, input_id: str):
    return await _call(request, "hold", conversation_id, input_id=input_id, mutation=True)


@router.post("/{conversation_id}/inputs/{input_id}/promote")
async def promote(request: Request, conversation_id: str, input_id: str):
    return await _call(request, "promote", conversation_id, input_id=input_id, mutation=True)
