"""Authenticated fixed-setting inspection and CAS; never an arbitrary settings API."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_run_composition_presets.routes import (
    NO_STORE_HEADERS,
    no_store_model,
    raise_http_error,
    require_authority,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

from .contracts import (
    ResponseConstructionSelectionEndpointConflict,
    ResponseConstructionSelectionEndpointOutcomeUnknown,
    ResponseConstructionSelectionEndpointRejected,
    ResponseConstructionSelectionEndpointUnavailable,
)

Revision = Annotated[int, Field(ge=1, le=2**53 - 1)]
ProviderId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,255}$")]


class ResponseConstructionSelectionReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: Revision | None
    operator_provider_ids: list[ProviderId] | None = Field(max_length=32)


class ResponseConstructionSelectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_id: Literal["response.construction.selection.v1"] = "response.construction.selection.v1"
    revision: Revision | None
    operator_provider_ids: list[ProviderId] | None = Field(max_length=32)


router = APIRouter(
    prefix="/api/v1/response-construction-selection", tags=["response-construction-selection"]
)


def _admit(request, services, authorization):
    require_authority(services, authorization)
    if request.query_params or request.headers.getlist("idempotency-key"):
        raise_http_error(422, "response_construction_selection_request_invalid")
    if services.response_construction_selection_endpoint is None:
        raise_http_error(503, "response_construction_selection_unavailable")
    return services.response_construction_selection_endpoint


async def _call(method, *, mutation=False, **arguments):
    try:
        result = await run_in_threadpool(method, **arguments)
    except ResponseConstructionSelectionEndpointConflict:
        raise_http_error(409, "response_construction_selection_revision_conflict")
    except ResponseConstructionSelectionEndpointRejected:
        raise_http_error(422, "response_construction_selection_request_invalid")
    except ResponseConstructionSelectionEndpointOutcomeUnknown:
        raise_http_error(503, "response_construction_selection_outcome_unknown")
    except ResponseConstructionSelectionEndpointUnavailable:
        raise_http_error(503, "response_construction_selection_unavailable")
    try:
        if mutation and result.revision is None:
            raise ValueError
        response = ResponseConstructionSelectionResponse(
            revision=result.revision,
            operator_provider_ids=None
            if result.operator_provider_ids is None
            else list(result.operator_provider_ids),
        )
    except AttributeError, TypeError, ValueError:
        raise_http_error(
            503,
            "response_construction_selection_outcome_unknown"
            if mutation
            else "response_construction_selection_unavailable",
        )
    return no_store_model(response)


@router.get("", response_model=ResponseConstructionSelectionResponse)
async def get_operator_provider_ids(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    endpoint = _admit(request, services, authorization)
    async for chunk in request.stream():
        if chunk:
            raise_http_error(422, "response_construction_selection_request_invalid")
    return await _call(endpoint.inspect)


@router.put("", response_model=ResponseConstructionSelectionResponse)
async def put_operator_provider_ids(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    endpoint = _admit(request, services, authorization)
    raw = await parse_bounded_json_body(
        request,
        maximum_bytes=16_384,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        body = ResponseConstructionSelectionReplaceRequest.model_validate(raw)
    except ValidationError:
        raise_http_error(422, "response_construction_selection_request_invalid")
    return await _call(
        endpoint.replace,
        mutation=True,
        expected_revision=body.expected_revision,
        operator_provider_ids=body.operator_provider_ids,
    )
