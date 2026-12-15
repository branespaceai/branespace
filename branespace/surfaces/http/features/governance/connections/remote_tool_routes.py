"""Authenticated source-specific client options and explicit saved choices."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from pydantic import TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_run_composition_presets.routes import (
    NO_STORE_HEADERS,
    no_store_model,
    raise_http_error,
    require_authority,
    require_no_idempotency_key,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

from .remote_tool_contracts import (
    RemoteSourceOAuthUnavailable,
    RemoteToolEndpointCatalogCallerUnavailable,
    RemoteToolEndpointClientSelectionRequired,
    RemoteToolEndpointConflict,
    RemoteToolEndpointOAuthReauthorizationRequired,
    RemoteToolEndpointOAuthRecoveryRequired,
    RemoteToolEndpointOutcomeUnknown,
    RemoteToolEndpointReviewExpiredAfterRefresh,
    RemoteToolEndpointUnavailable,
)
from .remote_tool_schemas import (
    OpaqueId,
    RemoteCatalogAuthorizeRequest,
    RemoteCatalogDiscoverRequest,
    RemoteCatalogGrantMutationResponse,
    RemoteCatalogGrantRequest,
    RemoteCatalogGrantResponse,
    RemoteCatalogLatestResponse,
    RemoteCatalogOperationResponse,
    RemoteClientChoiceMutationResponse,
    RemoteClientChoiceResponse,
    RemoteClientClearRequest,
    RemoteClientOptionsResponse,
    RemoteClientQuery,
    RemoteClientSaveRequest,
    RemoteSourceCreateRequest,
    RemoteSourceListQuery,
    RemoteSourceListResponse,
    RemoteSourceMutationResponse,
    RemoteSourceReadQuery,
    RemoteSourceResponse,
    RemoteSourceTransitionRequest,
    RemoteSourceUpdateRequest,
    SourceId,
)

router = APIRouter(prefix="/api/v1/agent-tool-remote-sources", tags=["agent-tool-remote-sources"])


@router.get("", response_model=RemoteSourceListResponse)
async def list_sources(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    query = await _query(request, RemoteSourceListQuery)
    projection = await _call(_endpoint(services).list_sources, **query)
    values = asdict(projection)
    values["sources"] = list(values["sources"])
    return no_store_model(RemoteSourceListResponse.model_validate(values))


@router.get("/{source_id}", response_model=RemoteSourceResponse)
async def get_source(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _source_id(source_id)
    await _query(request, RemoteSourceReadQuery)
    projection = await _call(_endpoint(services).get_source, source_id=source_id)
    if projection is None:
        raise_http_error(404, "Remote source was not found.")
    return no_store_model(RemoteSourceResponse.model_validate(asdict(projection)))


@router.post("", response_model=RemoteSourceMutationResponse)
async def create_source(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    body = await _body(request, RemoteSourceCreateRequest)
    projection = await _call(_endpoint(services).create_source, **body)
    return no_store_model(RemoteSourceMutationResponse.model_validate(asdict(projection)))


@router.put("/{source_id}", response_model=RemoteSourceMutationResponse)
async def update_source(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _custom_source_id(source_id)
    body = await _body(request, RemoteSourceUpdateRequest)
    projection = await _call(_endpoint(services).update_source, source_id=source_id, **body)
    return no_store_model(RemoteSourceMutationResponse.model_validate(asdict(projection)))


@router.post("/{source_id}/disable", response_model=RemoteSourceMutationResponse)
async def disable_source(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _custom_source_id(source_id)
    body = await _body(request, RemoteSourceTransitionRequest)
    projection = await _call(_endpoint(services).disable_source, source_id=source_id, **body)
    return no_store_model(RemoteSourceMutationResponse.model_validate(asdict(projection)))


@router.delete("/{source_id}", response_model=RemoteSourceMutationResponse)
async def delete_source(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _custom_source_id(source_id)
    body = await _body(request, RemoteSourceTransitionRequest)
    projection = await _call(_endpoint(services).delete_source, source_id=source_id, **body)
    return no_store_model(RemoteSourceMutationResponse.model_validate(asdict(projection)))


def _custom_source_id(value):
    try:
        return TypeAdapter(OpaqueId).validate_python(value)
    except ValidationError:
        raise_http_error(422, "Custom source identity is invalid.")


@router.get("/{source_id}/remote-client-options", response_model=RemoteClientOptionsResponse)
async def get_client_options(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _source_id(source_id)
    query = await _query(request)
    if request.headers.getlist("prefer") == ["include-gateway-renewal"]:
        query["include_gateway_renewal"] = True
    projection = await _call(_endpoint(services).client_options, source_id=source_id, **query)
    values = asdict(projection)
    values["options"] = list(values["options"])
    return no_store_model(RemoteClientOptionsResponse.model_validate(values))


@router.get("/{source_id}/remote-client-binding", response_model=RemoteClientChoiceResponse)
async def get_client_choice(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _source_id(source_id)
    query = await _query(request)
    projection = await _call(
        _endpoint(services).read_client_selection, source_id=source_id, **query
    )
    return no_store_model(RemoteClientChoiceResponse.model_validate(asdict(projection)))


@router.put("/{source_id}/remote-client-binding", response_model=RemoteClientChoiceMutationResponse)
async def put_client_choice(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _source_id(source_id)
    body = await _body(request, RemoteClientSaveRequest)
    projection = await _call(_endpoint(services).save_client_selection, source_id=source_id, **body)
    return no_store_model(RemoteClientChoiceMutationResponse.model_validate(asdict(projection)))


@router.delete(
    "/{source_id}/remote-client-binding", response_model=RemoteClientChoiceMutationResponse
)
async def delete_client_choice(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _source_id(source_id)
    body = await _body(request, RemoteClientClearRequest)
    projection = await _call(
        _endpoint(services).clear_client_selection, source_id=source_id, **body
    )
    return no_store_model(RemoteClientChoiceMutationResponse.model_validate(asdict(projection)))


@router.get("/{source_id}/catalog-authority", response_model=RemoteCatalogGrantResponse)
async def get_catalog_authority(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    return await _grant_review(request, services, source_id)


@router.get(
    "/{source_id}/catalog-authority/{authority_requirement_id}",
    response_model=RemoteCatalogGrantResponse,
)
async def inspect_catalog_authority(
    request: Request,
    source_id: str,
    authority_requirement_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    try:
        identity = TypeAdapter(OpaqueId).validate_python(authority_requirement_id)
    except ValidationError:
        raise_http_error(422, "Catalog authority identity is invalid.")
    return await _grant_review(request, services, source_id, identity)


@router.put("/{source_id}/catalog-authority", response_model=RemoteCatalogGrantMutationResponse)
async def authorize_catalog(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _source_id(source_id)
    body = await _body(request, RemoteCatalogAuthorizeRequest)
    projection = await _call(_endpoint(services).authorize_catalog, source_id=source_id, **body)
    return no_store_model(RemoteCatalogGrantMutationResponse.model_validate(asdict(projection)))


@router.delete("/{source_id}/catalog-authority", response_model=RemoteCatalogGrantMutationResponse)
async def revoke_catalog(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _source_id(source_id)
    body = await _body(request, RemoteCatalogGrantRequest)
    projection = await _call(_endpoint(services).revoke_catalog, source_id=source_id, **body)
    return no_store_model(RemoteCatalogGrantMutationResponse.model_validate(asdict(projection)))


async def _grant_review(request, services, source_id, identity=None):
    source_id = _source_id(source_id)
    query = await _query(request)
    projection = await _call(
        _endpoint(services).catalog_grant_requirement,
        source_id=source_id,
        authority_requirement_id=identity,
        **query,
    )
    return no_store_model(RemoteCatalogGrantResponse.model_validate(asdict(projection)))


@router.post("/{source_id}/catalog-operations", response_model=RemoteCatalogOperationResponse)
async def discover_catalog(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _source_id(source_id)
    body = await _body(request, RemoteCatalogDiscoverRequest)
    projection = await _call(_endpoint(services).discover_catalog, source_id=source_id, **body)
    return no_store_model(RemoteCatalogOperationResponse.model_validate(asdict(projection)))


@router.get("/{source_id}/catalog-operations", response_model=RemoteCatalogLatestResponse)
async def latest_catalog(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _source_id(source_id)
    query = await _query(request)
    projection = await _call(_endpoint(services).latest_catalog, source_id=source_id, **query)
    return no_store_model(RemoteCatalogLatestResponse.model_validate(asdict(projection)))


@router.get(
    "/{source_id}/catalog-operations/{operation_id}", response_model=RemoteCatalogOperationResponse
)
async def inspect_catalog(
    request: Request,
    source_id: str,
    operation_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    source_id = _source_id(source_id)
    try:
        operation_id = TypeAdapter(OpaqueId).validate_python(operation_id)
    except ValidationError:
        raise_http_error(422, "Catalog operation identity is invalid.")
    query = await _query(request)
    projection = await _call(
        _endpoint(services).inspect_catalog, source_id=source_id, operation_id=operation_id, **query
    )
    return no_store_model(RemoteCatalogOperationResponse.model_validate(asdict(projection)))


def _source_id(value):
    try:
        return TypeAdapter(SourceId).validate_python(value)
    except ValidationError:
        raise_http_error(422, "Remote source identity is invalid.")


async def _query(request, schema=RemoteClientQuery):
    try:
        async for chunk in request.stream():
            if chunk:
                raise_http_error(422, "Request body is not accepted for this operation.")
    except ClientDisconnect:
        raise_http_error(400, "Request disconnected before validation completed.")
    require_no_idempotency_key(request)
    pairs = list(request.query_params.multi_items())
    if len(pairs) != len(dict(pairs)):
        raise_http_error(422, "Duplicate remote tool query parameter.")
    return _validate(schema, dict(pairs))


async def _body(request, schema):
    if request.query_params:
        raise_http_error(422, "Query parameters are not accepted for this operation.")
    require_no_idempotency_key(request)
    body = await parse_bounded_json_body(
        request, maximum_bytes=4096, reject_duplicate_keys=True, headers=NO_STORE_HEADERS
    )
    return _validate(schema, body)


def _validate(schema, value):
    try:
        return schema.model_validate(value).model_dump()
    except ValidationError:
        raise_http_error(422, "Remote tool request is invalid.")


def _endpoint(services):
    if services.remote_tool_endpoint is None:
        raise_http_error(503, "Remote tool setup is unavailable.")
    return services.remote_tool_endpoint


async def _call(operation, **values):
    try:
        return await run_in_threadpool(operation, **values)
    except RemoteSourceOAuthUnavailable:
        raise_http_error(409, "remote_source_oauth_runtime_unavailable")
    except RemoteToolEndpointCatalogCallerUnavailable:
        raise_http_error(409, "remote_catalog_caller_unavailable")
    except RemoteToolEndpointClientSelectionRequired:
        raise_http_error(409, "remote_client_selection_required")
    except RemoteToolEndpointOAuthReauthorizationRequired:
        raise_http_error(409, "remote_oauth_reauthorization_required")
    except RemoteToolEndpointReviewExpiredAfterRefresh:
        raise_http_error(409, "remote_catalog_review_expired_after_refresh")
    except RemoteToolEndpointConflict:
        raise_http_error(409, "Remote tool settings changed; inspect the current choice and grant.")
    except RemoteToolEndpointOAuthRecoveryRequired:
        raise_http_error(503, "remote_catalog_oauth_recovery_required")
    except RemoteToolEndpointOutcomeUnknown:
        raise_http_error(
            503,
            "Remote tool command outcome is unknown; inspect its source, operation, "
            "saved choice or grant before continuing.",
        )
    except RemoteToolEndpointUnavailable:
        raise_http_error(503, "Remote tool setup is unavailable.")
