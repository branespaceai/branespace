from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_views.contracts import (
    PluginViewEndpoint,
    PluginViewEndpointInvalid,
    PluginViewEndpointNotFound,
    PluginViewEndpointUnavailable,
)
from branespace.surfaces.http.features.extensions.plugin_views.schemas import (
    FilePreviewOfferRequest,
    FilePreviewReadRequest,
    PluginViewAssetReadRequest,
    PluginViewAssetResponse,
    PluginViewOperationRequest,
    PluginViewToolResultReadRequest,
    PluginViewTypeCatalogResponse,
)
from branespace.surfaces.http.transport.request_validation import (
    parse_bounded_json_body,
    sanitized_validation_errors,
)

router = APIRouter(prefix="/api/v1", tags=["plugin-views"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_PLUGIN_VIEW_ASSET_REQUEST_BYTES = 16 * 1_024


async def _file_request(request, schema, services, authorization):
    require_authority(services, authorization)
    data = await parse_bounded_json_body(
        request, maximum_bytes=16 * 1024, reject_duplicate_keys=True, headers=NO_STORE_HEADERS
    )
    try:
        return schema.model_validate(data).model_dump()
    except ValidationError:
        raise_http_error(422, "File preview request is invalid.")


@router.post("/plugin-view-file-previews")
async def list_file_previews(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    data = await _file_request(request, FilePreviewOfferRequest, services, authorization)
    try:
        result = await run_in_threadpool(require_endpoint(services).list_file_previews, **data)
    except PluginViewEndpointUnavailable:
        raise_http_error(503, "File previews are unavailable.")
    return JSONResponse(content=dict(result), headers=NO_STORE_HEADERS)


@router.post("/plugin-view-file-previews/read")
async def read_file_preview(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> Response:
    data = await _file_request(request, FilePreviewReadRequest, services, authorization)
    try:
        content = await run_in_threadpool(require_endpoint(services).read_file_preview, **data)
    except PluginViewEndpointUnavailable:
        raise_http_error(404, "This saved file preview is no longer available.")
    return Response(
        content,
        media_type="application/octet-stream",
        headers={
            **NO_STORE_HEADERS,
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "attachment",
        },
    )


@router.get("/plugin-view-results")
async def get_plugin_view_results(
    conversation_id: Annotated[
        str, Query(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
    ],
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    try:
        value = await run_in_threadpool(
            require_endpoint(services).list_tool_results, conversation_id=conversation_id
        )
    except PluginViewEndpointUnavailable:
        raise_http_error(503, "Interactive query results are unavailable.")
    return JSONResponse(content=dict(value), headers=NO_STORE_HEADERS)


@router.post("/plugin-view-results/read")
async def post_plugin_view_result_read(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    payload = await parse_bounded_json_body(
        request, maximum_bytes=32 * 1024, reject_duplicate_keys=True, headers=NO_STORE_HEADERS
    )
    try:
        body = PluginViewToolResultReadRequest.model_validate(payload)
    except ValidationError:
        raise_http_error(422, "Interactive query result request is invalid.")
    try:
        value = await run_in_threadpool(
            require_endpoint(services).read_tool_result, **body.model_dump(exclude_unset=True)
        )
    except PluginViewEndpointUnavailable:
        raise_http_error(503, "This interactive query result is no longer available.")
    from branespace.kernel.domain.substrate.json_values import to_json_compatible

    return JSONResponse(content=to_json_compatible(value), headers=NO_STORE_HEADERS)


@router.post("/plugin-view-operations/invoke")
async def post_plugin_view_operation(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    authority_scope = require_authority(services, authorization)
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=80 * 1_024,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        body = PluginViewOperationRequest.model_validate(payload)
    except ValidationError:
        raise_http_error(422, "Plugin view operation request is invalid.")
    try:
        result = await run_in_threadpool(
            require_endpoint(services).invoke_operation,
            coordinate=body.model_dump(exclude={"payload", "operation_id", "action_id"}),
            payload=body.payload,
            operation_id=body.operation_id,
            action_id=body.action_id,
            authority_scope=authority_scope,
        )
    except PluginViewEndpointUnavailable:
        raise_http_error(503, "Plugin view operation is unavailable.")
    return JSONResponse(content=dict(result), headers=NO_STORE_HEADERS)


@router.get("/plugin-view-types", response_model=PluginViewTypeCatalogResponse)
async def get_plugin_view_types(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    try:
        projection = await run_in_threadpool(require_endpoint(services).list_view_types)
    except PluginViewEndpointUnavailable:
        raise_http_error(503, "Plugin view catalog is unavailable.")
    return JSONResponse(
        content=PluginViewTypeCatalogResponse.from_projection(projection).model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


@router.post("/plugin-view-assets/read", response_model=PluginViewAssetResponse)
async def post_plugin_view_asset_read(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    body = await parse_request(request)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).read_asset,
            **body.model_dump(exclude_none=True),
        )
    except PluginViewEndpointInvalid:
        raise_http_error(422, "Plugin view asset request is invalid.")
    except PluginViewEndpointNotFound:
        raise_http_error(404, "Plugin view asset was not found.")
    except PluginViewEndpointUnavailable:
        raise_http_error(503, "Plugin view asset is unavailable.")
    return JSONResponse(
        content=PluginViewAssetResponse.from_projection(projection).model_dump(
            mode="json", exclude_none=True
        ),
        headers=NO_STORE_HEADERS,
    )


async def parse_request(request: Request) -> PluginViewAssetReadRequest:
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_PLUGIN_VIEW_ASSET_REQUEST_BYTES,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        return PluginViewAssetReadRequest.model_validate(payload)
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
    try:
        decision = verifier.verify(authorization_header=authorization[0])
        if type(decision) is not LocalHttpCommandAuthorityDecision:
            raise TypeError
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not decision.allowed:
        raise_http_error(401, decision.reason)
    if decision.authority_scope is None:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return decision.authority_scope


def require_endpoint(services: HttpServices) -> PluginViewEndpoint:
    endpoint = services.plugin_view_endpoint
    if endpoint is None:
        raise_http_error(503, "Plugin view service was not configured.")
    return endpoint


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(status_code=status_code, detail=detail, headers=NO_STORE_HEADERS)


__all__ = ("router",)
