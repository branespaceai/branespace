from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.models.contracts import (
    ModelProviderOptionsProjection,
    ModelProviderOptionsReader,
)
from branespace.surfaces.http.features.models.schemas import ModelProviderOptionsResponse
from branespace.surfaces.http.transport.request_validation import require_unpadded_request_string

router = APIRouter(prefix="/api/v1/model-provider-options", tags=["model-provider-options"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MODEL_PROVIDER_OPTIONS_MAX_OPTIONS = 256
MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON = "model provider options unavailable."


@router.get("/{provider_id}", response_model=ModelProviderOptionsResponse)
async def get_model_provider_options(
    request: Request,
    provider_id: str,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    max_options: Annotated[list[str] | None, Query(alias="max_options")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    reader = require_reader(services)
    exact_provider_id = require_unpadded_request_string(
        "provider_id",
        provider_id,
        headers=NO_STORE_HEADERS,
    )
    exact_max_options = require_max_options(max_options)
    advice = wants_model_advice(request)
    try:
        projection = await run_in_threadpool(
            reader.list_options,
            provider_id=exact_provider_id,
            max_options=exact_max_options,
            **({"include_model_advice": True} if advice else {}),
        )
        require_projection(
            projection,
            requested_provider_id=exact_provider_id,
            max_options=exact_max_options,
        )
        response = ModelProviderOptionsResponse.from_projection(
            projection, include_model_advice=advice
        )
    except HTTPException:
        raise
    except Exception:
        raise_http_error(503, "Model provider options are unavailable.")
    return JSONResponse(
        status_code=200 if projection.state == "ready" else 503,
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


def wants_model_advice(request: Request) -> bool:
    return request.headers.getlist("accept") == ["application/json; profile=model-advice"]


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


def require_reader(services: HttpServices) -> ModelProviderOptionsReader:
    reader = services.model_provider_options_reader
    if reader is None:
        raise_http_error(503, "Model provider options reader was not configured.")
    return reader


def require_max_options(values: list[str] | None) -> int:
    if values is None:
        return MODEL_PROVIDER_OPTIONS_MAX_OPTIONS
    if type(values) is not list or len(values) != 1 or type(values[0]) is not str:
        raise_http_error(422, "max_options must occur at most once.")
    try:
        value = int(values[0])
    except ValueError:
        raise_http_error(422, "max_options must be an integer.")
    if value < 1 or value > MODEL_PROVIDER_OPTIONS_MAX_OPTIONS:
        raise_http_error(
            422,
            f"max_options must be between 1 and {MODEL_PROVIDER_OPTIONS_MAX_OPTIONS}.",
        )
    return value


def require_projection(
    projection: object,
    *,
    requested_provider_id: str,
    max_options: int,
) -> None:
    if (
        type(projection) is not ModelProviderOptionsProjection
        or projection.requested_provider_id != requested_provider_id
    ):
        raise TypeError
    if projection.state == "ready":
        if projection.reason is not None or projection.provider_id != requested_provider_id:
            raise TypeError
    elif projection.state == "unavailable":
        if (
            projection.reason != MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON
            or projection.provider_id not in {None, requested_provider_id}
            or projection.options
        ):
            raise TypeError
    else:
        raise TypeError
    if len(projection.options) > max_options:
        raise TypeError


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )
