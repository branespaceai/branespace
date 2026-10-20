from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.transport.request_validation import (
    parse_bounded_json_body,
    sanitized_validation_errors,
)

from .contracts import (
    SpatialSemanticNeighborhoodEndpoint,
    SpatialSemanticNeighborhoodEndpointBusy,
    SpatialSemanticNeighborhoodEndpointConflict,
    SpatialSemanticNeighborhoodEndpointCursorExpired,
    SpatialSemanticNeighborhoodEndpointCursorStale,
    SpatialSemanticNeighborhoodEndpointDenied,
    SpatialSemanticNeighborhoodEndpointNeedsAttention,
    SpatialSemanticNeighborhoodEndpointNotFound,
    SpatialSemanticNeighborhoodEndpointPending,
    SpatialSemanticNeighborhoodEndpointSourceRefreshPending,
    SpatialSemanticNeighborhoodEndpointSourceUnavailable,
    SpatialSemanticNeighborhoodEndpointUnavailable,
)
from .schemas import (
    SpatialSemanticNeighborhoodPageQueryRequest,
    SpatialSemanticNeighborhoodPageResponse,
    SpatialSemanticNeighborhoodQueryRequest,
    SpatialSemanticNeighborhoodResponse,
)

router = APIRouter(
    prefix="/api/v1/spatial-semantic-neighborhoods",
    tags=["spatial-semantic-neighborhoods"],
)

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_SPATIAL_QUERY_REQUEST_BYTES = 1_024


@router.post("/query", response_model=SpatialSemanticNeighborhoodResponse)
async def post_spatial_semantic_neighborhood_query(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    body = await parse_request(request)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).query,
            focus_session_id=body.focus_session_id,
            focus_turn_id=body.focus_turn_id,
            max_neighbors=body.max_neighbors,
        )
    except SpatialSemanticNeighborhoodEndpointNotFound:
        raise_http_error(404, "Spatial focus session or completed turn was not found.")
    except SpatialSemanticNeighborhoodEndpointConflict:
        raise_http_error(422, "Spatial semantic-neighborhood query was rejected.")
    except SpatialSemanticNeighborhoodEndpointDenied:
        raise_http_error(403, "Spatial semantic-neighborhood authority was denied.")
    except SpatialSemanticNeighborhoodEndpointNeedsAttention:
        raise_http_error(
            423,
            "Related-item indexing needs attention. A previous indexing request has an unconfirmed outcome.",
        )
    except SpatialSemanticNeighborhoodEndpointSourceUnavailable:
        raise_http_error(503, "relevance.source_unavailable")
    except SpatialSemanticNeighborhoodEndpointUnavailable:
        raise_http_error(503, "Spatial semantic-neighborhood provider is unavailable.")
    return JSONResponse(
        content=SpatialSemanticNeighborhoodResponse.from_projection(projection).model_dump(
            mode="json"
        ),
        headers=NO_STORE_HEADERS,
    )


@router.post("/paged-query", response_model=SpatialSemanticNeighborhoodPageResponse)
async def post_spatial_semantic_neighborhood_page_query(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    body = await parse_page_request(request)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).paged_query,
            focus_session_id=body.focus_session_id,
            focus_turn_id=body.focus_turn_id,
            page_size=body.page_size,
            cursor=body.cursor,
            caller_coordinate=authority_scope,
        )
    except SpatialSemanticNeighborhoodEndpointNotFound:
        raise_http_error(404, "Spatial focus session or completed turn was not found.")
    except SpatialSemanticNeighborhoodEndpointCursorExpired:
        raise_http_error(409, "Spatial semantic-neighborhood cursor has expired.")
    except SpatialSemanticNeighborhoodEndpointSourceRefreshPending:
        raise HTTPException(
            425,
            "relevance.source_refresh_pending",
            headers={**NO_STORE_HEADERS, "Retry-After": "2"},
        ) from None
    except SpatialSemanticNeighborhoodEndpointPending:
        raise HTTPException(
            425,
            "Related context is being indexed.",
            headers={**NO_STORE_HEADERS, "Retry-After": "2"},
        ) from None
    except SpatialSemanticNeighborhoodEndpointBusy:
        raise HTTPException(
            429,
            "relevance.query_busy",
            headers={**NO_STORE_HEADERS, "Retry-After": "2"},
        ) from None
    except SpatialSemanticNeighborhoodEndpointNeedsAttention:
        raise_http_error(
            423,
            "Related-item indexing needs attention. A previous indexing request has an unconfirmed outcome.",
        )
    except SpatialSemanticNeighborhoodEndpointCursorStale:
        raise_http_error(409, "Spatial semantic-neighborhood cursor is stale.")
    except SpatialSemanticNeighborhoodEndpointConflict:
        raise_http_error(422, "Spatial semantic-neighborhood query was rejected.")
    except SpatialSemanticNeighborhoodEndpointDenied:
        raise_http_error(403, "Spatial semantic-neighborhood authority was denied.")
    except SpatialSemanticNeighborhoodEndpointSourceUnavailable:
        raise_http_error(503, "relevance.source_unavailable")
    except SpatialSemanticNeighborhoodEndpointUnavailable:
        raise_http_error(503, "Spatial semantic-neighborhood provider is unavailable.")
    return JSONResponse(
        content=SpatialSemanticNeighborhoodPageResponse.from_projection(projection).model_dump(
            mode="json"
        ),
        headers=NO_STORE_HEADERS,
    )


async def parse_request(request: Request) -> SpatialSemanticNeighborhoodQueryRequest:
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_SPATIAL_QUERY_REQUEST_BYTES,
    )
    try:
        return SpatialSemanticNeighborhoodQueryRequest.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from exc


async def parse_page_request(
    request: Request,
) -> SpatialSemanticNeighborhoodPageQueryRequest:
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_SPATIAL_QUERY_REQUEST_BYTES,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        return SpatialSemanticNeighborhoodPageQueryRequest.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from exc


def require_authority(services: HttpServices, authorization: list[str] | None) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(503, "Local HTTP command authority verifier was not configured.")
    if type(authorization) is not list or len(authorization) != 1:
        raise_http_error(401, "Exactly one Authorization header is required.")
    authorization_header = authorization[0]
    if type(authorization_header) is not str:
        raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        authority = verifier.verify(authorization_header=authorization_header)
        if type(authority) is not LocalHttpCommandAuthorityDecision:
            raise TypeError
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not authority.allowed:
        raise_http_error(401, authority.reason)
    if authority.authority_scope is None:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return authority.authority_scope


def require_endpoint(services: HttpServices) -> SpatialSemanticNeighborhoodEndpoint:
    endpoint = services.spatial_semantic_neighborhood_endpoint
    if endpoint is None:
        raise_http_error(503, "Spatial semantic-neighborhood service was not configured.")
    return endpoint


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(status_code=status_code, detail=detail, headers=NO_STORE_HEADERS)


__all__ = ("router",)
