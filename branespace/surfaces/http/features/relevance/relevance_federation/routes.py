from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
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
    RelevanceAuthorizationEndpointConflict,
    RelevanceAuthorizationEndpointNotFound,
    RelevanceAuthorizationEndpointRejected,
    RelevanceAuthorizationEndpointUnavailable,
    RelevanceFederationEndpoint,
    RelevanceFederationEndpointBusy,
    RelevanceFederationEndpointNeedsAttention,
    RelevanceFederationEndpointNoEnabledRoutes,
    RelevanceFederationEndpointPending,
    RelevanceFederationEndpointPermissionNeeded,
    RelevanceFederationEndpointSourceRefreshPending,
    RelevanceFederationEndpointUnavailable,
)
from .schemas import (
    MAX_RELEVANCE_FEDERATION_HTTP_RESPONSE_BYTES,
    RelevanceAuthorizationGrantRequest,
    RelevanceAuthorizationInspectRequest,
    RelevanceAuthorizationListResponse,
    RelevanceAuthorizationRevokeRequest,
    RelevanceEmbeddingAuthorizationGrantRequest,
    RelevanceFederationQueryRequest,
    RelevanceFederationResponse,
    RelevanceIndexListResponse,
    RelevanceIndexResponse,
    RelevanceMaintenanceAuthorizationGrantRequest,
    RelevanceMaintenanceAuthorizationInspectRequest,
    RelevanceMaintenanceAuthorizationListResponse,
    RelevanceMaintenanceAuthorizationRevokeRequest,
    RelevanceReindexRequest,
)

router = APIRouter(
    prefix="/api/v1/relevance-federations",
    tags=["relevance-federations"],
)

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_RELEVANCE_FEDERATION_QUERY_REQUEST_BYTES = 18_432
MAX_RELEVANCE_AUTHORIZATION_REQUEST_BYTES = 2_048


@router.get("/indexes", response_model=RelevanceIndexListResponse)
def inspect_indexes(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    caller = require_authority(services, authorization)
    result = _call_authorization(
        services, lambda endpoint: endpoint.inspect_indexes(caller_coordinate=caller)
    )
    return _index_response(RelevanceIndexListResponse, result)


@router.post("/indexes/reindex", response_model=RelevanceIndexResponse)
async def start_reindex(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    caller = require_authority(services, authorization)
    body = await _parse_authorization_request(request, RelevanceReindexRequest)
    result = await run_in_threadpool(
        _call_authorization,
        services,
        lambda endpoint: endpoint.start_reindex(
            source_plugin_id=body.source_plugin_id,
            confirmation_digest=body.confirmation_digest,
            confirmed=body.confirmed,
            caller_coordinate=caller,
        ),
    )
    return _index_response(RelevanceIndexResponse, result)


def _index_response(model, result):
    try:
        content = model.model_validate(result).model_dump(mode="json")
        if len(canonical_json_bytes(content)) > MAX_RELEVANCE_FEDERATION_HTTP_RESPONSE_BYTES:
            raise ValueError
    except TypeError, ValueError:
        raise_http_error(503, "Index status is unavailable.")
    return JSONResponse(content=content, headers=NO_STORE_HEADERS)


@router.get(
    "/maintenance-authorizations",
    response_model=RelevanceMaintenanceAuthorizationListResponse,
)
def get_relevance_maintenance_authorizations(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    caller_coordinate = require_authority(services, authorization)
    pairs = request.query_params.multi_items()
    if len(pairs) != len(dict(pairs)):
        raise_http_error(422, "Indexing permission query is invalid.")
    try:
        query = RelevanceMaintenanceAuthorizationInspectRequest.model_validate(dict(pairs))
    except ValidationError:
        raise_http_error(422, "Indexing permission query is invalid.")
    projection = _call_authorization(
        services,
        lambda endpoint: endpoint.inspect_maintenance_authorizations(
            caller_coordinate=caller_coordinate,
            **query.model_dump(exclude_none=True),
        ),
    )
    return _maintenance_authorization_response(projection, source_plugin_id=query.source_plugin_id)


@router.post(
    "/maintenance-authorizations/grant",
    response_model=RelevanceMaintenanceAuthorizationListResponse,
)
async def grant_relevance_maintenance_authorization(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    caller_coordinate = require_authority(services, authorization)
    body = await _parse_authorization_request(
        request,
        RelevanceMaintenanceAuthorizationGrantRequest,
    )
    projection = await run_in_threadpool(
        _call_authorization,
        services,
        lambda endpoint: endpoint.grant_maintenance_authorization(
            source_plugin_id=body.source_plugin_id,
            authority_scope_digest=body.authority_scope_digest,
            authorize_exact_scope=body.authorize_exact_scope,
            caller_coordinate=caller_coordinate,
        ),
    )
    return _maintenance_authorization_response(projection)


@router.post(
    "/embedding-authorizations/grant",
    response_model=RelevanceMaintenanceAuthorizationListResponse,
)
async def grant_relevance_embedding_authorization(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    caller_coordinate = require_authority(services, authorization)
    body = await _parse_authorization_request(request, RelevanceEmbeddingAuthorizationGrantRequest)
    projection = await run_in_threadpool(
        _call_authorization,
        services,
        lambda endpoint: endpoint.grant_embedding_authorization(
            source_plugin_id=body.source_plugin_id,
            authority_scope_digest=body.authority_scope_digest,
            embedding_binding_digest=body.embedding_binding_digest,
            authorize_exact_scope=body.authorize_exact_scope,
            caller_coordinate=caller_coordinate,
        ),
    )
    return _maintenance_authorization_response(projection)


@router.post(
    "/maintenance-authorizations/revoke",
    response_model=RelevanceMaintenanceAuthorizationListResponse,
)
async def revoke_relevance_maintenance_authorization(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    caller_coordinate = require_authority(services, authorization)
    body = await _parse_authorization_request(
        request,
        RelevanceMaintenanceAuthorizationRevokeRequest,
    )
    projection = await run_in_threadpool(
        _call_authorization,
        services,
        lambda endpoint: endpoint.revoke_maintenance_authorization(
            source_plugin_id=body.source_plugin_id,
            authority_scope_digest=body.authority_scope_digest,
            revoke_exact_scope=body.revoke_exact_scope,
            caller_coordinate=caller_coordinate,
        ),
    )
    return _maintenance_authorization_response(projection)


@router.get(
    "/authorizations",
    response_model=RelevanceAuthorizationListResponse,
)
def get_relevance_authorizations(
    focus_session_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    focus_turn_id: str | None = None,
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    caller_coordinate = require_authority(services, authorization)
    body = _validate_inspection_request(
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
    )
    projection = _call_authorization(
        services,
        lambda endpoint: endpoint.inspect_authorizations(
            focus_session_id=body.focus_session_id,
            focus_turn_id=body.focus_turn_id,
            caller_coordinate=caller_coordinate,
        ),
    )
    return _authorization_response(projection)


@router.post(
    "/authorizations/grant",
    response_model=RelevanceAuthorizationListResponse,
)
async def grant_relevance_authorization(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    caller_coordinate = require_authority(services, authorization)
    body = await _parse_authorization_request(request, RelevanceAuthorizationGrantRequest)
    projection = await run_in_threadpool(
        _call_authorization,
        services,
        lambda endpoint: endpoint.grant_authorization(
            focus_session_id=body.focus_session_id,
            focus_turn_id=body.focus_turn_id,
            source_plugin_id=body.source_plugin_id,
            authority_scope_digest=body.authority_scope_digest,
            authorize_exact_scope=body.authorize_exact_scope,
            caller_coordinate=caller_coordinate,
        ),
    )
    return _authorization_response(projection)


@router.post(
    "/authorizations/revoke",
    response_model=RelevanceAuthorizationListResponse,
)
async def revoke_relevance_authorization(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    caller_coordinate = require_authority(services, authorization)
    body = await _parse_authorization_request(request, RelevanceAuthorizationRevokeRequest)
    projection = await run_in_threadpool(
        _call_authorization,
        services,
        lambda endpoint: endpoint.revoke_authorization(
            focus_session_id=body.focus_session_id,
            focus_turn_id=body.focus_turn_id,
            source_plugin_id=body.source_plugin_id,
            authority_scope_digest=body.authority_scope_digest,
            revoke_exact_scope=body.revoke_exact_scope,
            caller_coordinate=caller_coordinate,
        ),
    )
    return _authorization_response(projection)


@router.post("/query", response_model=RelevanceFederationResponse)
async def post_relevance_federation_query(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    caller_coordinate = require_authority(services, authorization)
    body = await parse_request(request)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).query,
            focus_session_id=body.focus_session_id,
            focus_turn_id=body.focus_turn_id,
            max_results=body.max_results,
            caller_coordinate=caller_coordinate,
            **(
                {}
                if body.source_plugin_ids is None
                else {
                    "source_plugin_ids": tuple(body.source_plugin_ids),
                }
            ),
        )
    except RelevanceFederationEndpointNoEnabledRoutes:
        raise_http_error(409, "No relevance-federation routes are enabled.")
    except RelevanceFederationEndpointSourceRefreshPending:
        raise HTTPException(
            425,
            "relevance.source_refresh_pending",
            headers={**NO_STORE_HEADERS, "Retry-After": "2"},
        ) from None
    except RelevanceFederationEndpointPending:
        raise HTTPException(
            425,
            "relevance.indexing_pending",
            headers={**NO_STORE_HEADERS, "Retry-After": "2"},
        ) from None
    except RelevanceFederationEndpointBusy:
        raise HTTPException(
            429,
            "relevance.query_busy",
            headers={**NO_STORE_HEADERS, "Retry-After": "2"},
        ) from None
    except RelevanceFederationEndpointPermissionNeeded:
        raise_http_error(403, "Relevance-federation query permission is needed.")
    except RelevanceFederationEndpointNeedsAttention:
        raise_http_error(
            423,
            "Related-item indexing needs attention. A previous indexing request has an unconfirmed outcome.",
        )
    except RelevanceFederationEndpointUnavailable:
        raise_http_error(503, "Relevance-federation query service is unavailable.")
    try:
        response = RelevanceFederationResponse.from_projection(projection)
    except TypeError, ValueError, ValidationError:
        raise_http_error(503, "Relevance-federation query service is unavailable.")
    content = response.model_dump(mode="json", exclude_none=True)
    if len(canonical_json_bytes(content)) > MAX_RELEVANCE_FEDERATION_HTTP_RESPONSE_BYTES:
        raise_http_error(503, "Relevance-federation query service is unavailable.")
    return JSONResponse(
        content=content,
        headers=NO_STORE_HEADERS,
    )


async def parse_request(request: Request) -> RelevanceFederationQueryRequest:
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_RELEVANCE_FEDERATION_QUERY_REQUEST_BYTES,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        return RelevanceFederationQueryRequest.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from exc


def _validate_inspection_request(
    *,
    focus_session_id: str,
    focus_turn_id: str | None,
) -> RelevanceAuthorizationInspectRequest:
    payload = {"focus_session_id": focus_session_id}
    if focus_turn_id is not None:
        payload["focus_turn_id"] = focus_turn_id
    try:
        return RelevanceAuthorizationInspectRequest.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from exc


async def _parse_authorization_request(
    request: Request,
    model: type[BaseModel],
) -> (
    RelevanceAuthorizationGrantRequest
    | RelevanceAuthorizationRevokeRequest
    | RelevanceMaintenanceAuthorizationGrantRequest
    | RelevanceMaintenanceAuthorizationRevokeRequest
    | RelevanceEmbeddingAuthorizationGrantRequest
    | RelevanceReindexRequest
):
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_RELEVANCE_AUTHORIZATION_REQUEST_BYTES,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        parsed = model.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    if type(parsed) not in {
        RelevanceReindexRequest,
        RelevanceAuthorizationGrantRequest,
        RelevanceAuthorizationRevokeRequest,
        RelevanceMaintenanceAuthorizationGrantRequest,
        RelevanceMaintenanceAuthorizationRevokeRequest,
        RelevanceEmbeddingAuthorizationGrantRequest,
    }:
        raise_http_error(503, "Relevance authorization request is unavailable.")
    return parsed


def _call_authorization(services: HttpServices, operation):
    endpoint = services.relevance_federation_endpoint
    if endpoint is None:
        raise_http_error(503, "Relevance authorization service is unavailable.")
    try:
        return operation(endpoint)
    except RelevanceAuthorizationEndpointNotFound:
        raise_http_error(404, "Relevance source was not found.")
    except RelevanceAuthorizationEndpointRejected:
        raise_http_error(422, "Relevance authorization command was rejected.")
    except RelevanceAuthorizationEndpointConflict:
        raise_http_error(409, "Relevance authorization scope is no longer current.")
    except RelevanceAuthorizationEndpointUnavailable:
        raise_http_error(503, "Relevance authorization service is unavailable.")


def _authorization_response(projection) -> JSONResponse:
    try:
        response = RelevanceAuthorizationListResponse.from_projection(projection)
    except TypeError, ValueError, ValidationError:
        raise_http_error(503, "Relevance authorization service is unavailable.")
    content = response.model_dump(mode="json", exclude_none=True)
    if len(canonical_json_bytes(content)) > MAX_RELEVANCE_FEDERATION_HTTP_RESPONSE_BYTES:
        raise_http_error(503, "Relevance authorization service is unavailable.")
    return JSONResponse(content=content, headers=NO_STORE_HEADERS)


def _maintenance_authorization_response(projection, *, source_plugin_id=None) -> JSONResponse:
    try:
        response = RelevanceMaintenanceAuthorizationListResponse.from_projection(projection)
    except TypeError, ValueError, ValidationError:
        raise_http_error(503, "Relevance maintenance authorization is unavailable.")
    if source_plugin_id is not None and any(
        route.source_plugin_id != source_plugin_id for route in response.routes
    ):
        raise_http_error(503, "Indexing permission response did not match the requested source.")
    content = response.model_dump(mode="json", exclude_none=True)
    if len(canonical_json_bytes(content)) > MAX_RELEVANCE_FEDERATION_HTTP_RESPONSE_BYTES:
        raise_http_error(503, "Relevance maintenance authorization is unavailable.")
    return JSONResponse(content=content, headers=NO_STORE_HEADERS)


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


def require_endpoint(services: HttpServices) -> RelevanceFederationEndpoint:
    endpoint = services.relevance_federation_endpoint
    if endpoint is None:
        raise_http_error(503, "Relevance-federation query service is unavailable.")
    return endpoint


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(status_code=status_code, detail=detail, headers=NO_STORE_HEADERS)


__all__ = ("router",)
