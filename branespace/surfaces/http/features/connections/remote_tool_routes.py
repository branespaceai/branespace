"""Authenticated source-specific client options and explicit saved choices."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from pydantic import TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agent_run_composition_presets.routes import (
    NO_STORE_HEADERS,
    no_store_model,
    raise_http_error,
    require_authority,
    require_no_idempotency_key,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

from .remote_tool_contracts import (
    RemoteToolEndpointConflict,
    RemoteToolEndpointOutcomeUnknown,
    RemoteToolEndpointUnavailable,
)
from .remote_tool_schemas import (
    RemoteClientChoiceMutationResponse,
    RemoteClientChoiceResponse,
    RemoteClientClearRequest,
    RemoteClientOptionsResponse,
    RemoteClientQuery,
    RemoteClientSaveRequest,
    SourceId,
)

router = APIRouter(prefix="/api/v1/agent-tool-remote-sources", tags=["agent-tool-remote-sources"])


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


def _source_id(value):
    try:
        return TypeAdapter(SourceId).validate_python(value)
    except ValidationError:
        raise_http_error(422, "Remote source identity is invalid.")


async def _query(request):
    async for chunk in request.stream():
        if chunk:
            raise_http_error(422, "Request body is not accepted for this operation.")
    require_no_idempotency_key(request)
    pairs = list(request.query_params.multi_items())
    if len(pairs) != len(dict(pairs)):
        raise_http_error(422, "Duplicate remote client query parameter.")
    return _validate(RemoteClientQuery, dict(pairs))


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
        raise_http_error(422, "Remote client request is invalid.")


def _endpoint(services):
    if services.remote_tool_endpoint is None:
        raise_http_error(503, "Remote tool setup is unavailable.")
    return services.remote_tool_endpoint


async def _call(operation, **values):
    try:
        return await run_in_threadpool(operation, **values)
    except RemoteToolEndpointConflict:
        raise_http_error(409, "Remote client selection changed; refresh before choosing again.")
    except RemoteToolEndpointOutcomeUnknown:
        raise_http_error(
            503,
            "Remote client selection outcome is unknown; inspect the saved choice before retrying.",
        )
    except RemoteToolEndpointUnavailable:
        raise_http_error(503, "Remote tool setup is unavailable.")
