"""Authenticated fixed-setting inspection and CAS; never an arbitrary settings API."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.governance.computer_delegation_policy import (
    MAX_EXACT_INTEGER,
    computer_delegation_policy_schema,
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
    ComputerDelegationPolicyEndpointConflict,
    ComputerDelegationPolicyEndpointOutcomeUnknown,
    ComputerDelegationPolicyEndpointRejected,
    ComputerDelegationPolicyEndpointUnavailable,
)

Revision = Annotated[int, Field(ge=1, le=2**53 - 1)]


def _policy_field(name):
    definition = computer_delegation_policy_schema()["properties"][name]
    return Field(
        title=definition["title"],
        description=definition["description"],
        ge=definition["minimum"],
        le=MAX_EXACT_INTEGER,
    )


class ComputerDelegationPolicyValues(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    maximum_computer_allowance: int = _policy_field("maximum_computer_allowance")
    maximum_delegation_lifetime_seconds: int = _policy_field("maximum_delegation_lifetime_seconds")


class ComputerDelegationPolicyReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: Revision | None
    policy: ComputerDelegationPolicyValues


class ComputerDelegationPolicyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_id: Literal["computer.delegation.policy.v1"] = "computer.delegation.policy.v1"
    revision: Revision | None
    capability_name: Literal["computer.execute"] = "computer.execute"
    authority_profile_id: Literal["computer.execute.policy.run_delegated.v1"] = (
        "computer.execute.policy.run_delegated.v1"
    )
    policy: ComputerDelegationPolicyValues
    policy_schema: dict[str, object]


router = APIRouter(prefix="/api/v1/computer-delegation-policy", tags=["computer-delegation-policy"])


def _admit(request, services, authorization):
    require_authority(services, authorization)
    if request.query_params or request.headers.getlist("idempotency-key"):
        raise_http_error(422, "computer_delegation_policy_request_invalid")
    if services.computer_delegation_policy_endpoint is None:
        raise_http_error(503, "computer_delegation_policy_unavailable")
    return services.computer_delegation_policy_endpoint


async def _call(method, *, mutation=False, **arguments):
    try:
        result = await run_in_threadpool(method, **arguments)
    except ComputerDelegationPolicyEndpointConflict:
        raise_http_error(409, "computer_delegation_policy_revision_conflict")
    except ComputerDelegationPolicyEndpointRejected:
        raise_http_error(422, "computer_delegation_policy_request_invalid")
    except ComputerDelegationPolicyEndpointOutcomeUnknown:
        raise_http_error(503, "computer_delegation_policy_outcome_unknown")
    except ComputerDelegationPolicyEndpointUnavailable:
        raise_http_error(503, "computer_delegation_policy_unavailable")
    try:
        if mutation and result.revision is None:
            raise ValueError
        response = ComputerDelegationPolicyResponse(
            revision=result.revision,
            policy=dict(result.policy),
            policy_schema=computer_delegation_policy_schema(),
        )
        return no_store_model(response)
    except Exception:
        raise_http_error(
            503,
            "computer_delegation_policy_outcome_unknown"
            if mutation
            else "computer_delegation_policy_unavailable",
        )


@router.get("", response_model=ComputerDelegationPolicyResponse)
async def get_policy(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
):
    endpoint = _admit(request, services, authorization)
    async for chunk in request.stream():
        if chunk:
            raise_http_error(422, "computer_delegation_policy_request_invalid")
    return await _call(endpoint.inspect)


@router.put("", response_model=ComputerDelegationPolicyResponse)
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
        body = ComputerDelegationPolicyReplaceRequest.model_validate(raw)
    except ValidationError:
        raise_http_error(422, "computer_delegation_policy_request_invalid")
    request.state.capability_policy_mutation_dispatched = True
    return await _call(
        endpoint.replace,
        mutation=True,
        expected_revision=body.expected_revision,
        policy=body.policy.model_dump(mode="json"),
    )
