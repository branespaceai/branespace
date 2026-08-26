from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.models.contracts import (
    ModelProviderAccountCatalogProjection,
    ModelProviderAccountCatalogReader,
)
from branespace.surfaces.http.features.models.schemas import (
    ModelProviderAccountCatalogRequest,
    ModelProviderAccountCatalogResponse,
)
from branespace.surfaces.http.transport.request_validation import (
    parse_bounded_json_body,
    require_unpadded_request_string,
)

router = APIRouter(
    prefix="/api/v1/model-provider-account-catalog",
    tags=["model-provider-account-catalog"],
)

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_CATALOG_REQUEST_BYTES = 1_024
UNAVAILABLE_REASON = "model provider account catalog unavailable."


@router.post("/{provider_id}/query", response_model=ModelProviderAccountCatalogResponse)
async def post_model_provider_account_catalog_query(
    provider_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    reader = require_reader(services)
    exact_provider_id = require_unpadded_request_string(
        "provider_id",
        provider_id,
        headers=NO_STORE_HEADERS,
    )
    try:
        body = await parse_bounded_json_body(
            request,
            maximum_bytes=MAX_CATALOG_REQUEST_BYTES,
            reject_duplicate_keys=True,
            headers=NO_STORE_HEADERS,
        )
        catalog_request = ModelProviderAccountCatalogRequest.model_validate(body)
    except ValidationError as exc:
        raise_http_error(422, "Model provider account catalog request was rejected.", exc)

    try:
        projection = await run_in_threadpool(
            reader.list_account_models,
            provider_id=exact_provider_id,
            max_models=catalog_request.max_models,
        )
        require_projection(
            projection,
            requested_provider_id=exact_provider_id,
            max_models=catalog_request.max_models,
        )
        response = ModelProviderAccountCatalogResponse.from_projection(projection)
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Model provider account catalog is unavailable.")
    return JSONResponse(
        status_code=200 if projection.state == "ready" else 503,
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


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
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not authority.allowed:
        raise_http_error(401, authority.reason)
    if authority.authority_scope is None:
        raise_http_error(503, "Local HTTP command authority scope was not configured.")
    return authority.authority_scope


def require_reader(services: HttpServices) -> ModelProviderAccountCatalogReader:
    reader = services.model_provider_account_catalog_reader
    if reader is None:
        raise_http_error(503, "Model provider account catalog reader was not configured.")
    return reader


def require_projection(
    projection: object,
    *,
    requested_provider_id: str,
    max_models: int,
) -> None:
    if (
        type(projection) is not ModelProviderAccountCatalogProjection
        or projection.requested_provider_id != requested_provider_id
        or len(projection.models) > max_models
    ):
        raise TypeError
    if projection.state == "ready":
        if projection.reason is not None or projection.provider_id != requested_provider_id:
            raise TypeError
    elif projection.state == "unavailable":
        if (
            projection.reason != UNAVAILABLE_REASON
            or projection.provider_id not in {None, requested_provider_id}
            or projection.models
        ):
            raise TypeError
    else:
        raise TypeError


def raise_http_error(
    status_code: int,
    detail: str,
    cause: Exception | None = None,
) -> NoReturn:
    error = HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )
    if cause is None:
        raise error
    raise error from cause
