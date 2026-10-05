"""One authenticated, generation-fenced operator restart; no process selectors."""

import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from starlette.responses import JSONResponse

from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    json_object_without_duplicate_keys,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.runtime_reconciliation import (
    arm_runtime_restart_after_response,
)
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.local_access.presenter_routes import (
    require_authority,
)

router = APIRouter(tags=["shell-runtime"])
_NO_STORE = {"Cache-Control": "no-store"}


@router.post("/api/v1/shell/runtime/restart")
async def restart_runtime(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    if request.query_params or request.headers.getlist("content-type") != ["application/json"]:
        raise HTTPException(422, "Invalid restart request.", headers=_NO_STORE)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 512:
            raise HTTPException(422, "Invalid restart request.", headers=_NO_STORE)
        raw.extend(chunk)
    try:
        payload = json.loads(
            raw.decode("utf-8"), object_pairs_hook=json_object_without_duplicate_keys
        )
        if type(payload) is not dict or set(payload) != {"expected_generation_id", "confirmed"}:
            raise ValueError
        generation = payload["expected_generation_id"]
        if type(generation) is not str or str(UUID(generation)) != generation:
            raise ValueError
        if payload["confirmed"] is not True:
            raise ValueError
    except ValueError, JsonValueValidationError, RecursionError:
        raise HTTPException(422, "Invalid restart request.", headers=_NO_STORE) from None
    command = services.runtime_restart_command
    if command is None:
        raise HTTPException(503, "runtime.restart_unavailable", headers=_NO_STORE)
    result = command.admit(
        expected_generation_id=generation, command_origin=LOCAL_HTTP_COMMAND_ORIGIN
    )
    if result == "stale_generation":
        raise HTTPException(409, "The runtime has already changed.", headers=_NO_STORE)
    if result != "accepted":
        raise HTTPException(503, "runtime.restart_unavailable", headers=_NO_STORE)
    arm_runtime_restart_after_response(request.scope)
    return JSONResponse(
        {"state": "restarting", "generation_id": generation}, status_code=202, headers=_NO_STORE
    )
