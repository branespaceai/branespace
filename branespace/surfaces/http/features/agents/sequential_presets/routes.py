from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_run_composition_presets.routes import (
    no_store_model,
    parse_request,
    raise_http_error,
    require_authority,
    require_list_query,
    require_no_idempotency_key,
    require_preset_id,
    wants_input_support,
)

from .contracts import (
    SequentialAgentRunCompositionPresetEndpoint,
    SequentialAgentRunCompositionPresetEndpointConflict,
    SequentialAgentRunCompositionPresetEndpointNotFound,
    SequentialAgentRunCompositionPresetEndpointOutcomeUnknown,
    SequentialAgentRunCompositionPresetEndpointRejected,
    SequentialAgentRunCompositionPresetEndpointUnavailable,
)
from .schemas import (
    SequentialAgentRunCompositionPresetDefaultClearRequest,
    SequentialAgentRunCompositionPresetDefaultMutationResponse,
    SequentialAgentRunCompositionPresetDefaultSetRequest,
    SequentialAgentRunCompositionPresetDeleteRequest,
    SequentialAgentRunCompositionPresetDocumentRequest,
    SequentialAgentRunCompositionPresetListResponse,
    SequentialAgentRunCompositionPresetMutationResponse,
    SequentialAgentRunCompositionPresetReplaceRequest,
    SequentialAgentRunCompositionPresetResponse,
    SequentialAgentRunCompositionPresetResponseV2,
    SequentialAgentRunCompositionPresetResponseV3,
    SequentialAgentRunCompositionPresetResponseV4,
    SequentialAgentRunCompositionPresetResponseV5,
)

router = APIRouter(
    prefix="/api/v1/agent-run-sequential-composition-presets",
    tags=["agent-run-sequential-composition-presets"],
)


@router.get("", response_model=SequentialAgentRunCompositionPresetListResponse)
async def get_sequential_agent_run_composition_presets(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    limit, after_preset_id = require_list_query(request)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).list_presets,
            limit=limit,
            after_preset_id=after_preset_id,
        )
    except SequentialAgentRunCompositionPresetEndpointUnavailable:
        raise_http_error(503, "Sequential composition preset registry is unavailable.")
    return no_store_model(
        SequentialAgentRunCompositionPresetListResponse.from_projection(
            projection,
            include_input_support=wants_input_support(request),
        )
    )


@router.put(
    "/default",
    response_model=SequentialAgentRunCompositionPresetDefaultMutationResponse,
)
async def put_sequential_agent_run_composition_preset_default(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    body = await parse_request(
        request,
        SequentialAgentRunCompositionPresetDefaultSetRequest,
    )
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).set_default,
            preset_id=body.preset_id,
            expected_revision=body.expected_revision,
        )
    except SequentialAgentRunCompositionPresetEndpointConflict:
        raise_http_error(409, "Sequential composition preset default revision conflict.")
    except SequentialAgentRunCompositionPresetEndpointRejected:
        raise_http_error(422, "Sequential composition preset default was rejected.")
    except SequentialAgentRunCompositionPresetEndpointOutcomeUnknown:
        raise_http_error(503, "Sequential preset outcome is unknown; refetch first.")
    except SequentialAgentRunCompositionPresetEndpointUnavailable:
        raise_http_error(503, "Sequential composition preset service is unavailable.")
    return no_store_model(
        SequentialAgentRunCompositionPresetDefaultMutationResponse.from_projection(projection)
    )


@router.delete(
    "/default",
    response_model=SequentialAgentRunCompositionPresetDefaultMutationResponse,
)
async def delete_sequential_agent_run_composition_preset_default(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    body = await parse_request(
        request,
        SequentialAgentRunCompositionPresetDefaultClearRequest,
    )
    if (body.expected_preset_id is None) != (body.expected_preset_revision is None):
        raise_http_error(422, "Default preset identity must be supplied together.")
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).clear_default,
            expected_preset_id=body.expected_preset_id,
            expected_preset_revision=body.expected_preset_revision,
        )
    except SequentialAgentRunCompositionPresetEndpointConflict:
        raise_http_error(409, "Sequential composition preset default revision conflict.")
    except SequentialAgentRunCompositionPresetEndpointRejected:
        raise_http_error(422, "Sequential composition preset default was rejected.")
    except SequentialAgentRunCompositionPresetEndpointOutcomeUnknown:
        raise_http_error(503, "Sequential preset outcome is unknown; refetch first.")
    except SequentialAgentRunCompositionPresetEndpointUnavailable:
        raise_http_error(503, "Sequential composition preset service is unavailable.")
    return no_store_model(
        SequentialAgentRunCompositionPresetDefaultMutationResponse.from_projection(projection)
    )


@router.post("", response_model=SequentialAgentRunCompositionPresetMutationResponse)
async def post_sequential_agent_run_composition_preset(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    body = await parse_request(request, SequentialAgentRunCompositionPresetDocumentRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).create_preset,
            **body.model_dump(),
        )
    except SequentialAgentRunCompositionPresetEndpointConflict:
        raise_http_error(409, "Sequential composition preset identity conflict.")
    except SequentialAgentRunCompositionPresetEndpointRejected:
        raise_http_error(422, "Sequential composition preset command was rejected.")
    except SequentialAgentRunCompositionPresetEndpointOutcomeUnknown:
        raise_http_error(503, "Sequential preset outcome is unknown; refetch first.")
    except SequentialAgentRunCompositionPresetEndpointUnavailable:
        raise_http_error(503, "Sequential composition preset service is unavailable.")
    return no_store_model(
        SequentialAgentRunCompositionPresetMutationResponse.from_projection(projection)
    )


@router.get(
    "/{preset_id}",
    response_model=(
        SequentialAgentRunCompositionPresetResponse
        | SequentialAgentRunCompositionPresetResponseV2
        | SequentialAgentRunCompositionPresetResponseV3
        | SequentialAgentRunCompositionPresetResponseV4
        | SequentialAgentRunCompositionPresetResponseV5
    ),
)
async def get_sequential_agent_run_composition_preset(
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).get_preset,
            preset_id=require_preset_id(preset_id),
        )
    except SequentialAgentRunCompositionPresetEndpointNotFound:
        raise_http_error(404, "Sequential composition preset was not found.")
    except SequentialAgentRunCompositionPresetEndpointUnavailable:
        raise_http_error(503, "Sequential composition preset registry is unavailable.")
    return no_store_model(SequentialAgentRunCompositionPresetResponse.from_projection(projection))


@router.put(
    "/{preset_id}",
    response_model=SequentialAgentRunCompositionPresetMutationResponse,
)
async def put_sequential_agent_run_composition_preset(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    body = await parse_request(request, SequentialAgentRunCompositionPresetReplaceRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).replace_preset,
            preset_id=require_preset_id(preset_id),
            **body.model_dump(),
        )
    except SequentialAgentRunCompositionPresetEndpointConflict:
        raise_http_error(409, "Sequential composition preset revision conflict.")
    except SequentialAgentRunCompositionPresetEndpointNotFound:
        raise_http_error(404, "Sequential composition preset was not found.")
    except SequentialAgentRunCompositionPresetEndpointRejected:
        raise_http_error(422, "Sequential composition preset command was rejected.")
    except SequentialAgentRunCompositionPresetEndpointOutcomeUnknown:
        raise_http_error(503, "Sequential preset outcome is unknown; refetch first.")
    except SequentialAgentRunCompositionPresetEndpointUnavailable:
        raise_http_error(503, "Sequential composition preset service is unavailable.")
    return no_store_model(
        SequentialAgentRunCompositionPresetMutationResponse.from_projection(projection)
    )


@router.delete(
    "/{preset_id}",
    response_model=SequentialAgentRunCompositionPresetMutationResponse,
)
async def delete_sequential_agent_run_composition_preset(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    body = await parse_request(request, SequentialAgentRunCompositionPresetDeleteRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).delete_preset,
            preset_id=require_preset_id(preset_id),
            expected_revision=body.expected_revision,
        )
    except SequentialAgentRunCompositionPresetEndpointConflict:
        raise_http_error(409, "Sequential composition preset revision conflict.")
    except SequentialAgentRunCompositionPresetEndpointRejected:
        raise_http_error(422, "Sequential composition preset command was rejected.")
    except SequentialAgentRunCompositionPresetEndpointOutcomeUnknown:
        raise_http_error(503, "Sequential preset outcome is unknown; refetch first.")
    except SequentialAgentRunCompositionPresetEndpointUnavailable:
        raise_http_error(503, "Sequential composition preset service is unavailable.")
    return no_store_model(
        SequentialAgentRunCompositionPresetMutationResponse.from_projection(projection)
    )


def require_endpoint(
    services: HttpServices,
) -> SequentialAgentRunCompositionPresetEndpoint:
    endpoint = services.sequential_agent_run_composition_preset_endpoint
    if endpoint is None:
        raise_http_error(503, "Sequential composition preset service was not configured.")
    return endpoint
