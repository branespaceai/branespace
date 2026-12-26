from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services, require_authority
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.transport.no_store import raise_http_error
from branespace.surfaces.http.transport.request_validation import (
    parse_bounded_json_body,
    sanitized_validation_errors,
)

from .manager_contracts import (
    MemoryManagerEndpoint,
    MemoryManagerEndpointInvalid,
    MemoryManagerEndpointOutcomeUnknown,
    MemoryManagerEndpointUnavailable,
)
from .manager_schemas import (
    MemoryManagerForgetRequest,
    MemoryManagerForgetResponse,
    MemoryManagerQueryRequest,
    MemoryManagerQueryResponse,
)

router = APIRouter(prefix="/api/v1/memory/items", tags=["memory-manager"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_MEMORY_MANAGER_REQUEST_BYTES = 4_096


@router.post("/query", response_model=MemoryManagerQueryResponse)
async def post_memory_items_query(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    body = await parse_request(request, request_type=MemoryManagerQueryRequest)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.query,
            limit=body.limit,
            search=body.search,
            cursor=body.cursor,
        )
    except MemoryManagerEndpointInvalid:
        raise_http_error(422, "Memory items query is invalid.")
    except MemoryManagerEndpointUnavailable:
        raise_http_error(503, "Memory manager is unavailable.")
    return JSONResponse(
        content=MemoryManagerQueryResponse.from_projection(projection).model_dump(
            mode="json",
            exclude_none=True,
        ),
        headers=NO_STORE_HEADERS,
    )


@router.post("/forget", response_model=MemoryManagerForgetResponse)
async def post_memory_item_forget(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    body = await parse_request(request, request_type=MemoryManagerForgetRequest)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.forget,
            action_id=body.action_id,
            memory_id=body.memory_id,
            memory_scope_id=body.memory_scope_id,
            expected_revision=body.expected_revision,
        )
    except MemoryManagerEndpointInvalid:
        raise_http_error(422, "Memory item forget request is invalid.")
    except MemoryManagerEndpointOutcomeUnknown:
        raise_http_error(
            503,
            "Memory item forget outcome is unknown; refetch before another command.",
        )
    except MemoryManagerEndpointUnavailable:
        raise_http_error(503, "Memory manager is unavailable.")
    return JSONResponse(
        content=MemoryManagerForgetResponse.from_projection(projection).model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


async def parse_request(
    request: Request,
    *,
    request_type: type[MemoryManagerQueryRequest] | type[MemoryManagerForgetRequest],
) -> MemoryManagerQueryRequest | MemoryManagerForgetRequest:
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_MEMORY_MANAGER_REQUEST_BYTES,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        return request_type.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from exc


def require_endpoint(services: HttpServices) -> MemoryManagerEndpoint:
    endpoint = services.memory_manager_endpoint
    if endpoint is None:
        raise_http_error(503, "Memory manager was not configured.")
    return endpoint


__all__ = ("router",)
