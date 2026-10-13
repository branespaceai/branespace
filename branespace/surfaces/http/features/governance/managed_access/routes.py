from __future__ import annotations

from dataclasses import asdict
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetValidationError,
    validate_preset_id,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_session_title,
)
from branespace.kernel.ports.governance.managed_access import (
    MANAGED_ARTIFACT_CONTRACT,
    MANAGED_CONTEXTUAL_EXECUTION_CONTRACT,
    MANAGED_CONTEXTUAL_INPUT_CONTRACT,
    MANAGED_EXECUTION_CONTRACT,
    MANAGED_INPUT_CONTRACT,
)
from branespace.surfaces.http.features.governance.managed_access.contracts import (
    ManagedConversationEndpoint,
    ManagedEndpointError,
)
from branespace.surfaces.http.transport.idempotency import require_idempotency_key
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

NO_STORE = {"Cache-Control": "no-store"}
ERROR_STATUSES = {
    "authentication_required": 401,
    "membership_required": 403,
    "upgrade_required": 426,
    "workspace_changed": 409,
    "not_found": 404,
    "invalid_request": 422,
    "conflict": 409,
    "outcome_unknown": 409,
    "unavailable": 503,
}


router = APIRouter(prefix="/api/managed/v1", tags=["managed-conversations"])


@router.get("/deployment")
async def deployment(request: Request) -> JSONResponse:
    _query(request, set())
    value = await _invoke(_endpoint(request).deployment)
    payload = asdict(value)
    if getattr(request.app.state, "managed_execution_endpoint", None) is not None:
        payload["supported_contracts"] = (*value.supported_contracts, MANAGED_EXECUTION_CONTRACT)
        if getattr(request.app.state.managed_execution_endpoint, "contextual_available", False):
            payload["supported_contracts"] = (
                *payload["supported_contracts"],
                MANAGED_CONTEXTUAL_EXECUTION_CONTRACT,
            )
    if getattr(request.app.state, "managed_input_endpoint", None) is not None:
        payload["supported_contracts"] = (*payload["supported_contracts"], MANAGED_INPUT_CONTRACT)
        if getattr(request.app.state.managed_input_endpoint, "contextual_available", False):
            payload["supported_contracts"] = (
                *payload["supported_contracts"],
                MANAGED_CONTEXTUAL_INPUT_CONTRACT,
            )
    if getattr(request.app.state, "managed_artifact_endpoint", None) is not None:
        payload["supported_contracts"] = (
            *payload["supported_contracts"],
            MANAGED_ARTIFACT_CONTRACT,
        )
    return JSONResponse(payload, headers=NO_STORE)


@router.get("/profile")
async def profile(request: Request) -> JSONResponse:
    endpoint = _endpoint(request)
    authority = _authority(request)
    _query(request, set())
    value = await _invoke(endpoint.profile, **authority)
    return JSONResponse(asdict(value), headers=NO_STORE)


@router.get("/conversation-presets")
async def conversation_presets(request: Request) -> JSONResponse:
    _query(request, {"limit", "after_preset_id"})
    raw = request.query_params.get("limit", "50")
    if len(raw) > 3 or not raw.isascii() or not raw.isdecimal() or not 1 <= int(raw) <= 100:
        _error("invalid_request")
    after = request.query_params.get("after_preset_id")
    try:
        if after is not None:
            validate_preset_id(after)
    except AgentRunCompositionPresetValidationError:
        _error("invalid_request")
    value = await _invoke(
        _endpoint(request).presets, **_authority(request), limit=int(raw), after_preset_id=after
    )
    return JSONResponse(asdict(value), headers=NO_STORE)


@router.post("/conversations")
async def create(request: Request) -> JSONResponse:
    endpoint = _endpoint(request)
    authority = _authority(request)
    _query(request, set())
    try:
        body = await parse_bounded_json_body(
            request, maximum_bytes=256, reject_duplicate_keys=True, headers=NO_STORE
        )
    except HTTPException as exc:
        raise HTTPException(exc.status_code, "invalid_request", headers=NO_STORE) from None
    if body != {}:
        _error("invalid_request")
    keys = request.headers.getlist("Idempotency-Key")
    if len(keys) != 1:
        _error("invalid_request")
    try:
        key = require_idempotency_key("Idempotency-Key", keys[0])
    except HTTPException:
        _error("invalid_request")
    value = await _invoke(endpoint.create, idempotency_key=key, **authority)
    return JSONResponse(
        asdict(value), status_code=200 if value.duplicate else 201, headers=NO_STORE
    )


@router.get("/conversations")
async def list_conversations(request: Request) -> JSONResponse:
    endpoint = _endpoint(request)
    authority = _authority(request)
    _query(request, {"limit", "include_archived"})
    raw = request.query_params.get("limit", "50")
    if len(raw) > 3 or not raw.isascii() or not raw.isdecimal() or not 1 <= int(raw) <= 100:
        _error("invalid_request")
    include_archived = request.query_params.get("include_archived", "false")
    if include_archived not in {"true", "false"}:
        _error("invalid_request")
    values = await _invoke(
        endpoint.list, limit=int(raw), include_archived=include_archived == "true", **authority
    )
    return JSONResponse({"conversations": [asdict(value) for value in values]}, headers=NO_STORE)


@router.get("/conversations/{conversation_id}")
async def get_conversation(request: Request, conversation_id: str) -> JSONResponse:
    endpoint = _endpoint(request)
    authority = _authority(request)
    _query(request, set())
    try:
        if str(UUID(conversation_id)) != conversation_id:
            _error("not_found")
    except ValueError:
        _error("not_found")
    value = await _invoke(endpoint.get, conversation_id=conversation_id, **authority)
    return JSONResponse(asdict(value), headers=NO_STORE)


@router.post("/conversations/metadata-operations/{operation_id}/inspect")
async def inspect_metadata_operation(request: Request, operation_id: str) -> JSONResponse:
    endpoint = _endpoint(request)
    authority = _authority(request)
    _query(request, set())
    if request.headers.getlist("Idempotency-Key"):
        _error("invalid_request")
    try:
        body = await parse_bounded_json_body(
            request, maximum_bytes=512, reject_duplicate_keys=True, headers=NO_STORE
        )
    except HTTPException as exc:
        raise HTTPException(exc.status_code, "invalid_request", headers=NO_STORE) from None
    if type(body) is not dict or set(body) != {"action", "conversation_id"}:
        _error("invalid_request")
    value = await _invoke(
        endpoint.inspect_metadata_operation, operation_id=operation_id, **body, **authority
    )
    return JSONResponse(asdict(value), headers=NO_STORE)


@router.get("/conversations/{conversation_id}/history")
async def conversation_history(request: Request, conversation_id: str) -> JSONResponse:
    endpoint = _endpoint(request)
    authority = _authority(request)
    _query(request, {"before_sequence"})
    try:
        if str(UUID(conversation_id)) != conversation_id:
            _error("not_found")
    except ValueError:
        _error("not_found")
    before = request.query_params.get("before_sequence")
    if before is not None and (
        len(before) > 19
        or not before.isascii()
        or not before.isdecimal()
        or not 1 <= int(before) <= 2**63 - 1
    ):
        _error("invalid_request")
    value = await _invoke(
        endpoint.history,
        conversation_id=conversation_id,
        before_sequence=None if before is None else int(before),
        **authority,
    )
    return JSONResponse(asdict(value), headers=NO_STORE)


@router.post("/conversations/{conversation_id}/rename")
async def rename_conversation(request: Request, conversation_id: str) -> JSONResponse:
    return await _metadata_command(request, conversation_id, "rename")


@router.post("/conversations/{conversation_id}/archive")
async def archive_conversation(request: Request, conversation_id: str) -> JSONResponse:
    return await _metadata_command(request, conversation_id, "archive")


@router.post("/conversations/{conversation_id}/restore")
async def restore_conversation(request: Request, conversation_id: str) -> JSONResponse:
    return await _metadata_command(request, conversation_id, "restore")


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(request: Request, conversation_id: str) -> JSONResponse:
    return await _metadata_command(request, conversation_id, "delete")


@router.post("/conversations/{conversation_id}/cleanup")
async def cleanup_conversation(request: Request, conversation_id: str) -> JSONResponse:
    return await _metadata_command(request, conversation_id, "cleanup")


async def _metadata_command(request, conversation_id, action):
    endpoint = _endpoint(request)
    authority = _authority(request)
    _query(request, set())
    try:
        if str(UUID(conversation_id)) != conversation_id:
            _error("not_found")
    except ValueError:
        _error("not_found")
    try:
        body = await parse_bounded_json_body(
            request, maximum_bytes=1_024, reject_duplicate_keys=True, headers=NO_STORE
        )
    except HTTPException as exc:
        raise HTTPException(exc.status_code, "invalid_request", headers=NO_STORE) from None
    arguments = {}
    if action == "rename":
        if type(body) is not dict or set(body) != {"title"}:
            _error("invalid_request")
        try:
            arguments["title"] = validate_session_title(body["title"])
        except AgentSessionTurnValidationError:
            _error("invalid_request")
    elif body != {}:
        _error("invalid_request")
    if action == "cleanup":
        value = await _invoke(endpoint.cleanup, conversation_id=conversation_id, **authority)
        return JSONResponse(asdict(value), headers=NO_STORE)
    keys = request.headers.getlist("Idempotency-Key")
    if len(keys) != 1:
        _error("invalid_request")
    try:
        key = require_idempotency_key("Idempotency-Key", keys[0])
    except HTTPException:
        _error("invalid_request")
    method = {
        "rename": endpoint.rename,
        "archive": endpoint.archive,
        "restore": endpoint.restore,
        "delete": endpoint.delete,
    }[action]
    value = await _invoke(
        method, conversation_id=conversation_id, idempotency_key=key, **authority, **arguments
    )
    return JSONResponse(asdict(value), headers=NO_STORE)


def _endpoint(request: Request) -> ManagedConversationEndpoint:
    return request.app.state.managed_endpoint


def _authority(request: Request) -> dict[str, str]:
    authorizations = request.headers.getlist("Authorization")
    contracts = request.headers.getlist("Branespace-Contract")
    if len(authorizations) != 1 or len(authorizations[0]) > 32_775:
        _error("authentication_required")
    if len(contracts) != 1 or len(contracts[0]) > 128:
        _error("upgrade_required")
    target = {}
    for header, name in (("Branespace-Store", "store_id"), ("Branespace-History", "history_id")):
        values = request.headers.getlist(header)
        if len(values) != 1 or len(values[0]) != 36:
            _error("workspace_changed")
        try:
            if str(UUID(values[0])) != values[0]:
                _error("workspace_changed")
        except ValueError:
            _error("workspace_changed")
        target[name] = values[0]
    return {"authorization": authorizations[0], "contract": contracts[0], **target}


def _query(request: Request, allowed: set[str]) -> None:
    if any(
        key not in allowed or len(request.query_params.getlist(key)) != 1
        for key in request.query_params
    ):
        _error("invalid_request")


async def _invoke(method, **kwargs):
    try:
        return await run_in_threadpool(method, **kwargs)
    except ManagedEndpointError as exc:
        _error(exc.code)


def _error(code: str) -> None:
    raise HTTPException(ERROR_STATUSES[code], code, headers=NO_STORE)
