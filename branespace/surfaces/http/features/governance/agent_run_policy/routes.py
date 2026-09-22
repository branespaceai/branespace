"""Authenticated fixed-setting inspection and CAS; never an arbitrary settings API."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.governance.agent_run_policy import (
    MAX_EXACT_INTEGER,
    agent_run_policy_schema,
)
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
    AgentRunPolicyEndpointConflict,
    AgentRunPolicyEndpointOutcomeUnknown,
    AgentRunPolicyEndpointRejected,
    AgentRunPolicyEndpointUnavailable,
)

Revision = Annotated[int, Field(ge=1, le=2**53 - 1)]


def _policy_field(name):
    definition = agent_run_policy_schema()["properties"][name]
    return Field(
        title=definition["title"],
        description=definition["description"],
        ge=definition["minimum"],
        le=MAX_EXACT_INTEGER,
    )


class AgentRunPolicyValues(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    maximum_model_rounds: int = _policy_field("maximum_model_rounds")


class AgentRunPolicyReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: Revision | None
    policy: AgentRunPolicyValues


class AgentRunPolicyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_id: Literal["agent.run.policy.v1"] = "agent.run.policy.v1"
    revision: Revision | None
    capability_name: Literal["agent.run"] = "agent.run"
    authority_profile_id: Literal["agent.run.policy.execution.v1"] = "agent.run.policy.execution.v1"
    policy: AgentRunPolicyValues
    policy_schema: dict[str, object]


router = APIRouter(prefix="/api/v1/agent-run-policy", tags=["agent-run-policy"])


def _admit(request, services, authorization):
    require_authority(services, authorization)
    if request.query_params or request.headers.getlist("idempotency-key"):
        raise_http_error(422, "agent_run_policy_request_invalid")
    if services.agent_run_policy_endpoint is None:
        raise_http_error(503, "agent_run_policy_unavailable")
    return services.agent_run_policy_endpoint


async def _call(method, *, mutation=False, **arguments):
    try:
        result = await run_in_threadpool(method, **arguments)
    except AgentRunPolicyEndpointConflict:
        raise_http_error(409, "agent_run_policy_revision_conflict")
    except AgentRunPolicyEndpointRejected:
        raise_http_error(422, "agent_run_policy_request_invalid")
    except AgentRunPolicyEndpointOutcomeUnknown:
        raise_http_error(503, "agent_run_policy_outcome_unknown")
    except AgentRunPolicyEndpointUnavailable:
        raise_http_error(503, "agent_run_policy_unavailable")
    try:
        if mutation and result.revision is None:
            raise ValueError
        response = AgentRunPolicyResponse(
            revision=result.revision,
            policy=dict(result.policy),
            policy_schema=agent_run_policy_schema(),
        )
        return no_store_model(response)
    except Exception:
        raise_http_error(
            503,
            "agent_run_policy_outcome_unknown" if mutation else "agent_run_policy_unavailable",
        )


@router.get("", response_model=AgentRunPolicyResponse)
async def get_policy(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    endpoint = _admit(request, services, authorization)
    async for chunk in request.stream():
        if chunk:
            raise_http_error(422, "agent_run_policy_request_invalid")
    return await _call(endpoint.inspect)


@router.put("", response_model=AgentRunPolicyResponse)
async def put_policy(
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
        body = AgentRunPolicyReplaceRequest.model_validate(raw)
    except ValidationError:
        raise_http_error(422, "agent_run_policy_request_invalid")
    request.state.capability_policy_mutation_dispatched = True
    return await _call(
        endpoint.replace,
        mutation=True,
        expected_revision=body.expected_revision,
        policy=body.policy.model_dump(mode="json"),
    )
