"""Family-isolated, authenticated selection and profile CRUD. No tool invocation."""

from __future__ import annotations

import re
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_run_composition_presets.routes import (
    NO_STORE_HEADERS,
    no_store_model,
    raise_http_error,
    require_authority,
    require_list_query,
    require_no_idempotency_key,
    require_preset_id,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

from .contracts import (
    SequentialAgentRunCompositionPresetEndpointCatalogExpired,
    SequentialAgentRunCompositionPresetEndpointConflict,
    SequentialAgentRunCompositionPresetEndpointConnectionReviewRequired,
    SequentialAgentRunCompositionPresetEndpointNotFound,
    SequentialAgentRunCompositionPresetEndpointOutcomeUnknown,
    SequentialAgentRunCompositionPresetEndpointRejected,
    SequentialAgentRunCompositionPresetEndpointToolsChanged,
    SequentialAgentRunCompositionPresetEndpointUnavailable,
)
from .function_tool_schemas import (
    FunctionToolCompositionChoicesQuery,
    FunctionToolCompositionChoicesResponse,
    FunctionToolLeafDependentsQuery,
    FunctionToolLeafDependentsResponse,
    FunctionToolOptionsQuery,
    FunctionToolOptionsResponse,
    FunctionToolPresetCreateRequest,
    FunctionToolPresetListResponse,
    FunctionToolPresetMutationResponse,
    FunctionToolPresetReplaceRequest,
    FunctionToolPresetResponse,
)
from .schemas import SequentialAgentRunCompositionPresetDeleteRequest

router = APIRouter(prefix="/api/v1", tags=["agent-run-sequential-function-tools"])


@router.get(
    "/agent-run-sequential-function-tool-composition-options",
    response_model=FunctionToolCompositionChoicesResponse,
)
async def get_composition_choices(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    await _no_body(request)
    pairs = list(request.query_params.multi_items())
    if len(pairs) != len(dict(pairs)):
        raise_http_error(422, "Duplicate composition query parameter.")
    try:
        query = FunctionToolCompositionChoicesQuery.model_validate(dict(pairs))
    except ValidationError:
        raise_http_error(422, "Function tool composition query is invalid.")
    projection = await _call(_endpoint(services).composition_choices, **query.model_dump())
    return no_store_model(FunctionToolCompositionChoicesResponse.from_projection(projection))


@router.get(
    "/agent-run-sequential-function-tool-options", response_model=FunctionToolOptionsResponse
)
async def get_tool_options(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    await _no_body(request)
    pairs = list(request.query_params.multi_items())
    catalog_ids = [value for key, value in pairs if key == "remote_catalog_operation_ids"]
    scalar_pairs = [(key, value) for key, value in pairs if key != "remote_catalog_operation_ids"]
    if len(scalar_pairs) != len(dict(scalar_pairs)):
        raise_http_error(422, "Duplicate tool options query parameter.")
    try:
        query = FunctionToolOptionsQuery.model_validate(
            dict(scalar_pairs) | {"remote_catalog_operation_ids": catalog_ids}
        )
    except ValidationError:
        raise_http_error(422, "Tool options query is invalid.")
    projection = await _call(_endpoint(services).tool_options, **query.model_dump())
    values = asdict(projection)
    values["options"] = list(values["options"])
    return no_store_model(FunctionToolOptionsResponse.model_validate(values))


@router.get(
    "/agent-run-sequential-function-tool-composition-presets",
    response_model=FunctionToolPresetListResponse,
)
async def get_tool_presets(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    await _no_body(request)
    limit, after_preset_id = require_list_query(request)
    projection = await _call(
        _endpoint(services).list_presets, limit=limit, after_preset_id=after_preset_id
    )
    return no_store_model(FunctionToolPresetListResponse.from_projection(projection))


@router.get(
    "/agent-run-sequential-function-tool-composition-presets/{preset_id}",
    response_model=FunctionToolPresetResponse,
)
async def get_tool_preset(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    _no_query(request)
    await _no_body(request)
    projection = await _call(_endpoint(services).get_preset, preset_id=require_preset_id(preset_id))
    return no_store_model(FunctionToolPresetResponse.from_projection(projection))


@router.get(
    "/agent-run-sequential-function-tool-composition-presets/{preset_id}/tool-leaf-dependents",
    response_model=FunctionToolLeafDependentsResponse,
)
async def get_tool_leaf_dependents(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    await _no_body(request)
    pairs = list(request.query_params.multi_items())
    if len(pairs) != len(dict(pairs)):
        raise_http_error(422, "Duplicate dependency query parameter.")
    values = dict(pairs)
    limit = values.get("limit", "50")
    if re.fullmatch(r"[1-9][0-9]{0,2}", limit) is None:
        raise_http_error(422, "Dependency page size is invalid.")
    try:
        query = FunctionToolLeafDependentsQuery.model_validate(values | {"limit": int(limit)})
    except ValidationError:
        raise_http_error(422, "Dependency query is invalid.")
    projection = await _call(
        _endpoint(services).leaf_dependents,
        preset_id=require_preset_id(preset_id),
        **query.model_dump(),
    )
    return no_store_model(FunctionToolLeafDependentsResponse.from_projection(projection))


@router.post(
    "/agent-run-sequential-function-tool-composition-presets",
    response_model=FunctionToolPresetMutationResponse,
)
async def post_tool_preset(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    body = await _parse(request, FunctionToolPresetCreateRequest)
    projection = await _call(_endpoint(services).create_preset, **body.command_values())
    return no_store_model(FunctionToolPresetMutationResponse.from_projection(projection))


@router.put(
    "/agent-run-sequential-function-tool-composition-presets/{preset_id}",
    response_model=FunctionToolPresetMutationResponse,
)
async def put_tool_preset(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    preset_id = require_preset_id(preset_id)
    body = await _parse(request, FunctionToolPresetReplaceRequest)
    projection = await _call(
        _endpoint(services).replace_preset, preset_id=preset_id, **body.command_values()
    )
    return no_store_model(FunctionToolPresetMutationResponse.from_projection(projection))


@router.delete(
    "/agent-run-sequential-function-tool-composition-presets/{preset_id}",
    response_model=FunctionToolPresetMutationResponse,
)
async def delete_tool_preset(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    preset_id = require_preset_id(preset_id)
    body = await _parse(request, SequentialAgentRunCompositionPresetDeleteRequest)
    projection = await _call(
        _endpoint(services).delete_preset, preset_id=preset_id, **body.model_dump()
    )
    return no_store_model(FunctionToolPresetMutationResponse.from_projection(projection))


def _endpoint(services):
    endpoint = services.function_tool_preset_endpoint
    if endpoint is None:
        raise_http_error(503, "Function tool profile service is unavailable.")
    return endpoint


async def _call(operation, **values):
    try:
        return await run_in_threadpool(operation, **values)
    except SequentialAgentRunCompositionPresetEndpointConnectionReviewRequired:
        raise_http_error(409, "connection_tools_review_required")
    except SequentialAgentRunCompositionPresetEndpointToolsChanged:
        raise_http_error(409, "profile_tools_changed")
    except SequentialAgentRunCompositionPresetEndpointCatalogExpired:
        raise_http_error(409, "profile_catalog_expired")
    except SequentialAgentRunCompositionPresetEndpointConflict:
        raise_http_error(409, "Function tool selection or profile revision changed; refresh first.")
    except SequentialAgentRunCompositionPresetEndpointNotFound:
        raise_http_error(404, "Function tool profile was not found.")
    except SequentialAgentRunCompositionPresetEndpointRejected:
        raise_http_error(422, "Function tool profile command was rejected.")
    except SequentialAgentRunCompositionPresetEndpointOutcomeUnknown:
        raise_http_error(
            503, "Function tool profile outcome is unknown; refetch before another command."
        )
    except SequentialAgentRunCompositionPresetEndpointUnavailable:
        raise_http_error(503, "Function tool profile service is unavailable.")


async def _parse(request, schema):
    _no_query(request)
    require_no_idempotency_key(request)
    body = await parse_bounded_json_body(
        request,
        maximum_bytes=16_384,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        return schema.model_validate(body)
    except ValidationError:
        raise_http_error(422, "Function tool profile request is invalid.")


def _no_query(request):
    if request.query_params:
        raise_http_error(422, "Query parameters are not accepted for this operation.")


async def _no_body(request):
    async for chunk in request.stream():
        if chunk:
            raise_http_error(422, "Request body is not accepted for this operation.")
