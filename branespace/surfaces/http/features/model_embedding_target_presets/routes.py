from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.models.embedding_presets import (
    ModelEmbeddingTargetPresetValidationError,
    validate_embedding_preset_id,
)
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.transport.request_validation import (
    parse_bounded_json_body,
    sanitized_validation_errors,
)

from .contracts import (
    ModelEmbeddingTargetPresetEndpoint,
    ModelEmbeddingTargetPresetEndpointConflict,
    ModelEmbeddingTargetPresetEndpointNotFound,
    ModelEmbeddingTargetPresetEndpointOutcomeUnknown,
    ModelEmbeddingTargetPresetEndpointRejected,
    ModelEmbeddingTargetPresetEndpointUnavailable,
)
from .schemas import (
    ModelEmbeddingTargetPresetDefaultClearRequest,
    ModelEmbeddingTargetPresetDefaultMutationResponse,
    ModelEmbeddingTargetPresetDefaultSetRequest,
    ModelEmbeddingTargetPresetDeleteRequest,
    ModelEmbeddingTargetPresetDocumentRequest,
    ModelEmbeddingTargetPresetListResponse,
    ModelEmbeddingTargetPresetMutationResponse,
    ModelEmbeddingTargetPresetReplaceRequest,
    ModelEmbeddingTargetPresetResponse,
)

router = APIRouter(
    prefix="/api/v1/model-embedding-target-presets",
    tags=["model-embedding-target-presets"],
)

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_PRESET_REQUEST_BYTES = 4_096
DEFAULT_PRESET_LIST_LIMIT = 50
MAX_PRESET_LIST_LIMIT = 100


@router.get("", response_model=ModelEmbeddingTargetPresetListResponse)
async def get_model_embedding_target_presets(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    limit, after_preset_id = require_list_query(request)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.list_presets,
            limit=limit,
            after_preset_id=after_preset_id,
        )
    except ModelEmbeddingTargetPresetEndpointUnavailable:
        raise_http_error(503, "Embedding preset registry is temporarily unavailable.")
    return no_store_model(ModelEmbeddingTargetPresetListResponse.from_projection(projection))


@router.put(
    "/default",
    response_model=ModelEmbeddingTargetPresetDefaultMutationResponse,
)
async def put_model_embedding_target_preset_default(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    body = await parse_request(request, ModelEmbeddingTargetPresetDefaultSetRequest)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.set_default,
            preset_id=body.preset_id,
            expected_revision=body.expected_revision,
        )
    except ModelEmbeddingTargetPresetEndpointConflict:
        raise_http_error(409, "Embedding preset default revision conflict.")
    except ModelEmbeddingTargetPresetEndpointRejected:
        raise_http_error(422, "Embedding preset default command was rejected.")
    except ModelEmbeddingTargetPresetEndpointOutcomeUnknown:
        raise_http_error(
            503,
            "Embedding preset default outcome is unknown; refetch before another command.",
        )
    except ModelEmbeddingTargetPresetEndpointUnavailable:
        raise_http_error(503, "Embedding preset service is temporarily unavailable.")
    return no_store_model(
        ModelEmbeddingTargetPresetDefaultMutationResponse.from_projection(projection)
    )


@router.delete(
    "/default",
    response_model=ModelEmbeddingTargetPresetDefaultMutationResponse,
)
async def delete_model_embedding_target_preset_default(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    body = await parse_request(request, ModelEmbeddingTargetPresetDefaultClearRequest)
    if (body.expected_preset_id is None) != (body.expected_preset_revision is None):
        raise_http_error(422, "Default embedding preset identity must be supplied together.")
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(
            endpoint.clear_default,
            expected_preset_id=body.expected_preset_id,
            expected_preset_revision=body.expected_preset_revision,
        )
    except ModelEmbeddingTargetPresetEndpointConflict:
        raise_http_error(409, "Embedding preset default revision conflict.")
    except ModelEmbeddingTargetPresetEndpointRejected:
        raise_http_error(422, "Embedding preset default command was rejected.")
    except ModelEmbeddingTargetPresetEndpointOutcomeUnknown:
        raise_http_error(
            503,
            "Embedding preset default outcome is unknown; refetch before another command.",
        )
    except ModelEmbeddingTargetPresetEndpointUnavailable:
        raise_http_error(503, "Embedding preset service is temporarily unavailable.")
    return no_store_model(
        ModelEmbeddingTargetPresetDefaultMutationResponse.from_projection(projection)
    )


@router.post("", response_model=ModelEmbeddingTargetPresetMutationResponse)
async def post_model_embedding_target_preset(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    body = await parse_request(request, ModelEmbeddingTargetPresetDocumentRequest)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(endpoint.create_preset, **body.model_dump())
    except ModelEmbeddingTargetPresetEndpointConflict:
        raise_http_error(409, "Embedding preset identity conflict.")
    except ModelEmbeddingTargetPresetEndpointRejected:
        raise_http_error(422, "Embedding preset command was rejected.")
    except ModelEmbeddingTargetPresetEndpointOutcomeUnknown:
        raise_http_error(
            503,
            "Embedding preset outcome is unknown; refetch before another command.",
        )
    except ModelEmbeddingTargetPresetEndpointUnavailable:
        raise_http_error(503, "Embedding preset service is temporarily unavailable.")
    return no_store_model(ModelEmbeddingTargetPresetMutationResponse.from_projection(projection))


@router.get("/{preset_id}", response_model=ModelEmbeddingTargetPresetResponse)
async def get_model_embedding_target_preset(
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    preset_id = require_preset_id(preset_id)
    endpoint = require_endpoint(services)
    try:
        projection = await run_in_threadpool(endpoint.get_preset, preset_id=preset_id)
    except ModelEmbeddingTargetPresetEndpointNotFound:
        raise_http_error(404, "Embedding preset was not found.")
    except ModelEmbeddingTargetPresetEndpointUnavailable:
        raise_http_error(503, "Embedding preset registry is temporarily unavailable.")
    return no_store_model(ModelEmbeddingTargetPresetResponse.from_projection(projection))


@router.put("/{preset_id}", response_model=ModelEmbeddingTargetPresetMutationResponse)
async def put_model_embedding_target_preset(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    preset_id = require_preset_id(preset_id)
    body = await parse_request(request, ModelEmbeddingTargetPresetReplaceRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).replace_preset,
            preset_id=preset_id,
            **body.model_dump(),
        )
    except ModelEmbeddingTargetPresetEndpointConflict:
        raise_http_error(409, "Embedding preset revision conflict.")
    except ModelEmbeddingTargetPresetEndpointRejected:
        raise_http_error(422, "Embedding preset command was rejected.")
    except ModelEmbeddingTargetPresetEndpointOutcomeUnknown:
        raise_http_error(
            503,
            "Embedding preset outcome is unknown; refetch before another command.",
        )
    except ModelEmbeddingTargetPresetEndpointUnavailable:
        raise_http_error(503, "Embedding preset service is temporarily unavailable.")
    return no_store_model(ModelEmbeddingTargetPresetMutationResponse.from_projection(projection))


@router.delete("/{preset_id}", response_model=ModelEmbeddingTargetPresetMutationResponse)
async def delete_model_embedding_target_preset(
    request: Request,
    preset_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    require_no_idempotency_key(request)
    preset_id = require_preset_id(preset_id)
    body = await parse_request(request, ModelEmbeddingTargetPresetDeleteRequest)
    try:
        projection = await run_in_threadpool(
            require_endpoint(services).delete_preset,
            preset_id=preset_id,
            expected_revision=body.expected_revision,
        )
    except ModelEmbeddingTargetPresetEndpointConflict:
        raise_http_error(409, "Embedding preset revision conflict.")
    except ModelEmbeddingTargetPresetEndpointRejected:
        raise_http_error(422, "Embedding preset command was rejected.")
    except ModelEmbeddingTargetPresetEndpointOutcomeUnknown:
        raise_http_error(
            503,
            "Embedding preset outcome is unknown; refetch before another command.",
        )
    except ModelEmbeddingTargetPresetEndpointUnavailable:
        raise_http_error(503, "Embedding preset service is temporarily unavailable.")
    return no_store_model(ModelEmbeddingTargetPresetMutationResponse.from_projection(projection))


async def parse_request[RequestModel: BaseModel](
    request: Request,
    model: type[RequestModel],
) -> RequestModel:
    body = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_PRESET_REQUEST_BYTES,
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


def require_list_query(request: Request) -> tuple[int, str | None]:
    allowed = {"limit", "after_preset_id"}
    if any(key not in allowed for key in request.query_params):
        raise_http_error(422, "Unsupported embedding preset query parameter.")
    raw_limits = request.query_params.getlist("limit")
    if len(raw_limits) > 1:
        raise_http_error(422, "limit must be supplied at most once.")
    limit = DEFAULT_PRESET_LIST_LIMIT
    if raw_limits:
        raw_limit = raw_limits[0]
        if (
            not raw_limit
            or len(raw_limit) > 3
            or not raw_limit.isascii()
            or not raw_limit.isdecimal()
        ):
            raise_http_error(422, "limit must be an integer.")
        limit = int(raw_limit)
        if not 1 <= limit <= MAX_PRESET_LIST_LIMIT:
            raise_http_error(
                422,
                f"limit must be between 1 and {MAX_PRESET_LIST_LIMIT}.",
            )
    raw_after = request.query_params.getlist("after_preset_id")
    if len(raw_after) > 1:
        raise_http_error(422, "after_preset_id must be supplied at most once.")
    after = None if not raw_after else require_preset_id(raw_after[0])
    return limit, after


def require_preset_id(value: str) -> str:
    try:
        return validate_embedding_preset_id(value)
    except ModelEmbeddingTargetPresetValidationError:
        raise_http_error(422, "preset_id is invalid.")


def require_no_idempotency_key(request: Request) -> None:
    if request.headers.getlist("idempotency-key"):
        raise_http_error(422, "Idempotency-Key is not accepted for embedding presets.")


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


def require_endpoint(services: HttpServices) -> ModelEmbeddingTargetPresetEndpoint:
    endpoint = services.model_embedding_target_preset_endpoint
    if endpoint is None:
        raise_http_error(503, "Embedding preset service was not configured.")
    return endpoint


def no_store_model(response: BaseModel) -> JSONResponse:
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
