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
    SpatialSemanticRecordNeighborhoodEndpoint,
    SpatialSemanticRecordNeighborhoodEndpointConflict,
    SpatialSemanticRecordNeighborhoodEndpointCursorExpired,
    SpatialSemanticRecordNeighborhoodEndpointCursorStale,
    SpatialSemanticRecordNeighborhoodEndpointDenied,
    SpatialSemanticRecordNeighborhoodEndpointNotFound,
    SpatialSemanticRecordNeighborhoodEndpointUnavailable,
)
from .schemas import (
    SpatialSemanticRecordNeighborhoodPageQueryRequest,
    SpatialSemanticRecordNeighborhoodPageResponse,
    SpatialSemanticRecordNeighborhoodQueryRequest,
    SpatialSemanticRecordNeighborhoodResponse,
)

router = APIRouter(
    prefix="/api/v1/spatial-semantic-record-neighborhoods",
    tags=["spatial-semantic-record-neighborhoods"],
)

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_SPATIAL_RECORD_QUERY_REQUEST_BYTES = 1_024


@router.post("/query", response_model=SpatialSemanticRecordNeighborhoodResponse)
async def post_spatial_semantic_record_neighborhood_query(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    _require_authority(services, authorization)
    body = await _parse_request(request)
    try:
        projection = await run_in_threadpool(
            _require_endpoint(services).query,
            focus_session_id=body.focus_session_id,
            focus_turn_id=body.focus_turn_id,
            max_neighbors=body.max_neighbors,
        )
    except SpatialSemanticRecordNeighborhoodEndpointNotFound:
        _raise_http_error(404, "Spatial focus session or completed turn was not found.")
    except SpatialSemanticRecordNeighborhoodEndpointConflict:
        _raise_http_error(422, "Spatial semantic-record query was rejected.")
    except SpatialSemanticRecordNeighborhoodEndpointDenied:
        _raise_http_error(403, "Spatial semantic-record authority was denied.")
    except SpatialSemanticRecordNeighborhoodEndpointUnavailable:
        _raise_http_error(503, "Spatial semantic-record provider is unavailable.")
    return JSONResponse(
        content=SpatialSemanticRecordNeighborhoodResponse.from_projection(projection).model_dump(
            mode="json"
        ),
        headers=NO_STORE_HEADERS,
    )


@router.post("/paged-query", response_model=SpatialSemanticRecordNeighborhoodPageResponse)
async def post_spatial_semantic_record_neighborhood_page_query(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    authority_scope = _require_authority(services, authorization)
    body = await _parse_page_request(request)
    try:
        projection = await run_in_threadpool(
            _require_endpoint(services).paged_query,
            focus_session_id=body.focus_session_id,
            focus_turn_id=body.focus_turn_id,
            page_size=body.page_size,
            cursor=body.cursor,
            caller_coordinate=authority_scope,
        )
    except SpatialSemanticRecordNeighborhoodEndpointNotFound:
        _raise_http_error(404, "Spatial focus session or completed turn was not found.")
    except SpatialSemanticRecordNeighborhoodEndpointCursorExpired:
        _raise_http_error(409, "Spatial semantic-record cursor has expired.")
    except SpatialSemanticRecordNeighborhoodEndpointCursorStale:
        _raise_http_error(409, "Spatial semantic-record cursor is stale.")
    except SpatialSemanticRecordNeighborhoodEndpointConflict:
        _raise_http_error(422, "Spatial semantic-record query was rejected.")
    except SpatialSemanticRecordNeighborhoodEndpointDenied:
        _raise_http_error(403, "Spatial semantic-record authority was denied.")
    except SpatialSemanticRecordNeighborhoodEndpointUnavailable:
        _raise_http_error(503, "Spatial semantic-record provider is unavailable.")
    return JSONResponse(
        content=SpatialSemanticRecordNeighborhoodPageResponse.from_projection(
            projection
        ).model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


async def _parse_request(
    request: Request,
) -> SpatialSemanticRecordNeighborhoodQueryRequest:
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_SPATIAL_RECORD_QUERY_REQUEST_BYTES,
    )
    try:
        return SpatialSemanticRecordNeighborhoodQueryRequest.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from exc


async def _parse_page_request(
    request: Request,
) -> SpatialSemanticRecordNeighborhoodPageQueryRequest:
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_SPATIAL_RECORD_QUERY_REQUEST_BYTES,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        return SpatialSemanticRecordNeighborhoodPageQueryRequest.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from exc


def _require_authority(
    services: HttpServices,
    authorization: list[str] | None,
) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        _raise_http_error(503, "Local HTTP command authority verifier was not configured.")
    if type(authorization) is not list or len(authorization) != 1:
        _raise_http_error(401, "Exactly one Authorization header is required.")
    authorization_header = authorization[0]
    if type(authorization_header) is not str:
        _raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        authority = verifier.verify(authorization_header=authorization_header)
        if type(authority) is not LocalHttpCommandAuthorityDecision:
            raise TypeError
    except Exception:
        _raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not authority.allowed:
        _raise_http_error(401, authority.reason)
    if authority.authority_scope is None:
        _raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return authority.authority_scope


def _require_endpoint(
    services: HttpServices,
) -> SpatialSemanticRecordNeighborhoodEndpoint:
    endpoint = services.spatial_semantic_record_neighborhood_endpoint
    if endpoint is None:
        _raise_http_error(503, "Spatial semantic-record service was not configured.")
    return endpoint


def _raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )


__all__ = ("router",)
