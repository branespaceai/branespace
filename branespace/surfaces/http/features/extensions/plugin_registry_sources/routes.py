from __future__ import annotations

import re
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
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
    PluginRegistrySourceEndpoint,
    PluginRegistrySourceEndpointConflict,
    PluginRegistrySourceEndpointNotFound,
    PluginRegistrySourceEndpointOutcomeUnknown,
    PluginRegistrySourceEndpointRejected,
    PluginRegistrySourceEndpointUnavailable,
)
from .schemas import (
    SOURCE_ID_PATTERN,
    PluginAcquisitionInstallRequest,
    PluginAcquisitionResponse,
    PluginAcquisitionTrustRequest,
    PluginRegistryCatalogResponse,
    PluginRegistryProbeRequest,
    PluginRegistryProbeResponse,
    PluginRegistrySourceCreateRequest,
    PluginRegistrySourceDeleteRequest,
    PluginRegistrySourceGetResponse,
    PluginRegistrySourceListResponse,
    PluginRegistrySourceMutationResponse,
    PluginRegistrySourceReplaceRequest,
)

router = APIRouter(
    prefix="/api/v1/plugin-registries",
    tags=["plugin-registries"],
)

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_PLUGIN_REGISTRY_REQUEST_BYTES = 4_096
DEFAULT_CATALOG_PAGE = 1
DEFAULT_CATALOG_PAGE_SIZE = 12
MAX_CATALOG_PAGE = 10_000
MAX_CATALOG_PAGE_SIZE = 50
MAX_CATALOG_QUERY_BYTES = 128


@router.post("/{source_id}/acquisition/{operation}")
async def post_registry_acquisition(
    request: Request,
    source_id: str,
    operation: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    require_empty_query(request)
    source_id = require_source_id(source_id)
    requests = {
        "probe": PluginRegistrySourceDeleteRequest,
        "trust": PluginAcquisitionTrustRequest,
        "install": PluginAcquisitionInstallRequest,
        "reconcile": PluginAcquisitionInstallRequest,
    }
    if operation not in requests:
        raise_http_error(404, "Unknown registry acquisition operation.")
    body = await parse_request(request, requests[operation])
    # Acquisition includes a bounded network preparation and a local mutation.
    # Preserve settlement if a browser disconnects; never replay an unknown result.
    from branespace.surfaces.http.features.extensions.plugin_management.routes import (
        _run_lifecycle_command_to_settlement,
        arm_runtime_rollover_after_response,
        runtime_reconciliation,
    )

    try:
        result, cancellation = await _run_lifecycle_command_to_settlement(
            require_endpoint(services).acquisition,
            operation=operation,
            source_id=source_id,
            **body.model_dump(),
        )
    except PluginRegistrySourceEndpointConflict:
        raise_http_error(409, "Registry source changed; refresh it before another operation.")
    except PluginRegistrySourceEndpointOutcomeUnknown:
        raise_unknown_outcome()
    except PluginRegistrySourceEndpointRejected as exc:
        raise_http_error(422, str(exc))
    except PluginRegistrySourceEndpointUnavailable:
        raise_http_error(503, "Registry acquisition is temporarily unavailable.")
    payload = PluginAcquisitionResponse.model_validate(result).model_dump(exclude_none=True)
    if operation in {"install", "reconcile"}:
        reconciliation = runtime_reconciliation(required=True, services=services)
        payload["runtime_reconciliation"] = reconciliation
        if reconciliation == "managed_reconnect":
            arm_runtime_rollover_after_response(request.scope)
    if cancellation is not None:
        raise cancellation
    return JSONResponse(payload, headers=NO_STORE_HEADERS)


@router.get("", response_model=PluginRegistrySourceListResponse)
async def get_plugin_registry_sources(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    require_empty_query(request)
    try:
        projection = await run_in_threadpool(require_endpoint(services).list_sources)
    except PluginRegistrySourceEndpointUnavailable:
        raise_http_error(503, "Plugin registry sources are temporarily unavailable.")
    return no_store_model(PluginRegistrySourceListResponse, projection)


@router.post("/probe", response_model=PluginRegistryProbeResponse)
async def post_plugin_registry_probe(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    require_empty_query(request)
    body = await parse_request(request, PluginRegistryProbeRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).probe_source,
            **body.model_dump(),
        )
    except PluginRegistrySourceEndpointRejected:
        raise_http_error(422, "Plugin registry probe was rejected.")
    except PluginRegistrySourceEndpointUnavailable:
        raise_http_error(503, "Plugin registry is temporarily unavailable.")
    return no_store_model(PluginRegistryProbeResponse, {"probe": projection})


@router.post("", response_model=PluginRegistrySourceMutationResponse)
async def post_plugin_registry_source(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    require_empty_query(request)
    body = await parse_request(request, PluginRegistrySourceCreateRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).create_source,
            **body.model_dump(),
        )
    except PluginRegistrySourceEndpointConflict:
        raise_http_error(409, "Plugin registry source identity conflict.")
    except PluginRegistrySourceEndpointRejected:
        raise_http_error(422, "Plugin registry source command was rejected.")
    except PluginRegistrySourceEndpointOutcomeUnknown:
        raise_unknown_outcome()
    except PluginRegistrySourceEndpointUnavailable:
        raise_http_error(503, "Plugin registry source service is temporarily unavailable.")
    return no_store_model(PluginRegistrySourceMutationResponse, projection)


@router.get("/{source_id}", response_model=PluginRegistrySourceGetResponse)
async def get_plugin_registry_source(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    require_empty_query(request)
    validated_source_id = require_source_id(source_id)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).get_source,
            source_id=validated_source_id,
        )
    except PluginRegistrySourceEndpointNotFound:
        raise_http_error(404, "Plugin registry source was not found.")
    except PluginRegistrySourceEndpointUnavailable:
        raise_http_error(503, "Plugin registry source service is temporarily unavailable.")
    return no_store_model(PluginRegistrySourceGetResponse, {"source": projection})


@router.get("/{source_id}/catalog", response_model=PluginRegistryCatalogResponse)
async def get_plugin_registry_catalog(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    validated_source_id = require_source_id(source_id)
    q, page, page_size = require_catalog_query(request)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).list_catalog,
            source_id=validated_source_id,
            q=q,
            page=page,
            page_size=page_size,
        )
    except PluginRegistrySourceEndpointNotFound:
        raise_http_error(404, "Plugin registry source was not found.")
    except PluginRegistrySourceEndpointRejected:
        raise_http_error(422, "Plugin registry catalog request was rejected.")
    except PluginRegistrySourceEndpointUnavailable:
        raise_http_error(503, "Plugin registry catalog is temporarily unavailable.")
    return no_store_model(PluginRegistryCatalogResponse, projection)


@router.put("/{source_id}", response_model=PluginRegistrySourceMutationResponse)
async def put_plugin_registry_source(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    require_empty_query(request)
    validated_source_id = require_source_id(source_id)
    body = await parse_request(request, PluginRegistrySourceReplaceRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).replace_source,
            source_id=validated_source_id,
            **body.model_dump(),
        )
    except PluginRegistrySourceEndpointNotFound:
        raise_http_error(404, "Plugin registry source was not found.")
    except PluginRegistrySourceEndpointConflict:
        raise_http_error(409, "Plugin registry source revision conflict.")
    except PluginRegistrySourceEndpointRejected:
        raise_http_error(422, "Plugin registry source command was rejected.")
    except PluginRegistrySourceEndpointOutcomeUnknown:
        raise_unknown_outcome()
    except PluginRegistrySourceEndpointUnavailable:
        raise_http_error(503, "Plugin registry source service is temporarily unavailable.")
    return no_store_model(PluginRegistrySourceMutationResponse, projection)


@router.delete("/{source_id}", response_model=PluginRegistrySourceMutationResponse)
async def delete_plugin_registry_source(
    request: Request,
    source_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    require_empty_query(request)
    validated_source_id = require_source_id(source_id)
    body = await parse_request(request, PluginRegistrySourceDeleteRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).delete_source,
            source_id=validated_source_id,
            expected_revision=body.expected_revision,
        )
    except PluginRegistrySourceEndpointNotFound:
        raise_http_error(404, "Plugin registry source was not found.")
    except PluginRegistrySourceEndpointConflict:
        raise_http_error(409, "Plugin registry source revision conflict.")
    except PluginRegistrySourceEndpointRejected:
        raise_http_error(422, "Plugin registry source command was rejected.")
    except PluginRegistrySourceEndpointOutcomeUnknown:
        raise_unknown_outcome()
    except PluginRegistrySourceEndpointUnavailable:
        raise_http_error(503, "Plugin registry source service is temporarily unavailable.")
    return no_store_model(PluginRegistrySourceMutationResponse, projection)


async def parse_request[RequestModel: BaseModel](
    request: Request,
    model: type[RequestModel],
) -> RequestModel:
    body = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_PLUGIN_REGISTRY_REQUEST_BYTES,
        headers=NO_STORE_HEADERS,
    )
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=NO_STORE_HEADERS,
        ) from None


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


def require_endpoint(services: HttpServices) -> PluginRegistrySourceEndpoint:
    endpoint = services.plugin_registry_source_endpoint
    if endpoint is None:
        raise_http_error(503, "Plugin registry source service was not configured.")
    return endpoint


def require_source_id(value: str) -> str:
    if type(value) is not str or re.fullmatch(SOURCE_ID_PATTERN, value) is None:
        raise_http_error(422, "source_id is invalid.")
    return value


def require_no_idempotency_key(request: Request) -> None:
    if request.headers.getlist("idempotency-key"):
        raise_http_error(422, "Idempotency-Key is not accepted for plugin registries.")


def require_empty_query(request: Request) -> None:
    if request.query_params:
        raise_http_error(422, "This plugin registry operation does not accept query parameters.")


def require_catalog_query(request: Request) -> tuple[str | None, int, int]:
    allowed = {"q", "page", "page_size"}
    if any(key not in allowed for key in request.query_params):
        raise_http_error(422, "Unsupported plugin registry catalog query parameter.")
    q = require_optional_unique_query_value(request, "q")
    if q is not None:
        if q != q.strip() or not q or len(q.encode("utf-8")) > MAX_CATALOG_QUERY_BYTES:
            raise_http_error(
                422,
                "q must be a trimmed non-empty string of at most 128 UTF-8 bytes.",
            )
        if any(is_forbidden_query_character(character) for character in q):
            raise_http_error(422, "q contains unsupported characters.")
    page = require_integer_query(
        request,
        "page",
        default=DEFAULT_CATALOG_PAGE,
        maximum=MAX_CATALOG_PAGE,
    )
    page_size = require_integer_query(
        request,
        "page_size",
        default=DEFAULT_CATALOG_PAGE_SIZE,
        maximum=MAX_CATALOG_PAGE_SIZE,
    )
    return q, page, page_size


def require_optional_unique_query_value(request: Request, name: str) -> str | None:
    values = request.query_params.getlist(name)
    if len(values) > 1:
        raise_http_error(422, f"{name} must be supplied at most once.")
    return None if not values else values[0]


def require_integer_query(
    request: Request,
    name: str,
    *,
    default: int,
    maximum: int,
) -> int:
    raw_value = require_optional_unique_query_value(request, name)
    if raw_value is None:
        return default
    if (
        not raw_value
        or len(raw_value) > len(str(maximum))
        or not raw_value.isascii()
        or not raw_value.isdecimal()
    ):
        raise_http_error(422, f"{name} must be an integer.")
    value = int(raw_value)
    if not 1 <= value <= maximum:
        raise_http_error(422, f"{name} must be between 1 and {maximum}.")
    return value


def is_forbidden_query_character(character: str) -> bool:
    codepoint = ord(character)
    return codepoint <= 0x1F or 0x7F <= codepoint <= 0x9F or 0xD800 <= codepoint <= 0xDFFF


def raise_unknown_outcome() -> NoReturn:
    raise_http_error(
        503,
        "Plugin registry source outcome is unknown; refetch before another command.",
    )


def no_store_model(model: type[BaseModel], projection: object) -> JSONResponse:
    response = model.model_validate(projection, from_attributes=True)
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )
