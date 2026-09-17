"""Authenticated fixed-setting inspection and CAS; never an arbitrary settings API."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agent_run_composition_presets.routes import (
    NO_STORE_HEADERS,
    no_store_model,
    raise_http_error,
    require_authority,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

from .defaults_contracts import (
    AgentRunDefaultsEndpointConflict,
    AgentRunDefaultsEndpointOutcomeUnknown,
    AgentRunDefaultsEndpointRejected,
    AgentRunDefaultsEndpointUnavailable,
)

Revision = Annotated[int, Field(ge=1, le=2**53 - 1)]
ProviderId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,255}$")]


class AgentRunDefaultsValues(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    computer_allowance: int = Field(ge=1, le=16)
    delegation_lifetime_seconds: int = Field(ge=1, le=3600)
    response_operators: list[ProviderId] | None = Field(max_length=32)


class AgentRunDefaultsReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: Revision | None
    defaults: AgentRunDefaultsValues


class AgentRunDefaultsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_id: Literal["agent.run.defaults.v1"] = "agent.run.defaults.v1"
    revision: Revision | None
    defaults: AgentRunDefaultsValues


router = APIRouter(prefix="/api/v1/agent-run-defaults", tags=["agent-run-defaults"])


def _admit(request, services, authorization):
    require_authority(services, authorization)
    if request.query_params or request.headers.getlist("idempotency-key"):
        raise_http_error(422, "agent_run_defaults_request_invalid")
    if services.agent_run_defaults_endpoint is None:
        raise_http_error(503, "agent_run_defaults_unavailable")
    return services.agent_run_defaults_endpoint


async def _call(method, *, mutation=False, **arguments):
    try:
        result = await run_in_threadpool(method, **arguments)
    except AgentRunDefaultsEndpointConflict:
        raise_http_error(409, "agent_run_defaults_revision_conflict")
    except AgentRunDefaultsEndpointRejected:
        raise_http_error(422, "agent_run_defaults_request_invalid")
    except AgentRunDefaultsEndpointOutcomeUnknown:
        raise_http_error(503, "agent_run_defaults_outcome_unknown")
    except AgentRunDefaultsEndpointUnavailable:
        raise_http_error(503, "agent_run_defaults_unavailable")
    try:
        if mutation and result.revision is None:
            raise ValueError
        response = AgentRunDefaultsResponse(
            revision=result.revision, defaults=dict(result.defaults)
        )
    except AttributeError, TypeError, ValueError:
        raise_http_error(
            503,
            "agent_run_defaults_outcome_unknown" if mutation else "agent_run_defaults_unavailable",
        )
    return no_store_model(response)


@router.get("", response_model=AgentRunDefaultsResponse)
async def get_defaults(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    endpoint = _admit(request, services, authorization)
    async for chunk in request.stream():
        if chunk:
            raise_http_error(422, "agent_run_defaults_request_invalid")
    return await _call(endpoint.inspect)


@router.put("", response_model=AgentRunDefaultsResponse)
async def put_defaults(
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
        body = AgentRunDefaultsReplaceRequest.model_validate(raw)
    except ValidationError:
        raise_http_error(422, "agent_run_defaults_request_invalid")
    return await _call(
        endpoint.replace,
        mutation=True,
        expected_revision=body.expected_revision,
        defaults=body.defaults.model_dump(mode="json"),
    )
