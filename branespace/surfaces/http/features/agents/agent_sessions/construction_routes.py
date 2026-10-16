"""Authenticated, signed response-filter consent for ordinary conversation turns."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.application.update_admission import update_continuation
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    StrictSchema,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body
from branespace.surfaces.http.transport.trusted_shell_headers import (
    require_exact_presenter_session_id,
    require_shell_origin,
)

from .contracts import (
    AgentSessionEndpointNotFound,
    AgentSessionEndpointRejected,
    AgentSessionEndpointUnavailable,
)
from .routes import NO_STORE_HEADERS, raise_error, require_authority, require_endpoint

router = APIRouter(prefix="/api/v1/agent-sessions", tags=["agent-sessions"])


class ConversationConstructionDecisionRequest(StrictSchema):
    presenter_proof: dict


class ConversationConstructionReviewResponse(StrictSchema):
    schema_id: Literal["conversation.turn.response_construction_review.v1"]
    schema_version: Literal[1]
    session_id: str
    turn_id: str
    state: Literal["waiting", "prepared", "finished"]
    review: dict | None


async def _controls(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
    origin: Annotated[list[str] | None, Header(alias="Origin")] = None,
    presenter: Annotated[list[str] | None, Header(alias="Branespace-Presenter-Session-Id")] = None,
):
    if request.query_params:
        raise_error(422, "Response-filter review does not accept query parameters.")
    return require_endpoint(services), {
        "authority_scope": require_authority(services, authorization),
        "shell_origin": require_shell_origin(origin, required=request.method != "GET"),
        "presenter_session_id": require_exact_presenter_session_id(presenter),
    }


type Controls = Annotated[tuple, Depends(_controls)]


@router.get(
    "/{session_id}/turns/{turn_id}/response-construction",
    response_model=ConversationConstructionReviewResponse,
)
async def response_construction_review(
    session_id: str, turn_id: str, request: Request, controls: Controls
):
    _ids(session_id, turn_id)
    async for chunk in request.stream():
        if chunk:
            raise_error(422, "Response-filter review does not accept a request body.")
    endpoint, surface = controls
    return await _call(
        endpoint.response_construction_review,
        session_id=session_id,
        turn_id=turn_id,
        **surface,
    )


@router.post(
    "/{session_id}/turns/{turn_id}/response-construction/decisions",
    response_model=ConversationConstructionReviewResponse,
)
@update_continuation
async def decide_response_construction(
    session_id: str, turn_id: str, request: Request, controls: Controls
):
    _ids(session_id, turn_id)
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=20_000,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        command = ConversationConstructionDecisionRequest.model_validate(payload)
    except ValidationError:
        raise_error(422, "Response-filter decision is invalid.")
    endpoint, surface = controls
    return await _call(
        endpoint.decide_response_construction,
        session_id=session_id,
        turn_id=turn_id,
        proof=command.presenter_proof,
        **surface,
    )


def _ids(session_id, turn_id):
    try:
        validate_uuid("session_id", session_id)
        validate_uuid("turn_id", turn_id)
    except ValueError:
        raise_error(422, "Response-filter turn identity is invalid.")


async def _call(operation, **kwargs):
    try:
        result = await run_in_threadpool(operation, **kwargs)
    except AgentSessionEndpointNotFound as exc:
        raise_error(404, str(exc))
    except AgentSessionEndpointRejected as exc:
        raise_error(409, str(exc))
    except AgentSessionEndpointUnavailable as exc:
        raise_error(503, str(exc))
    try:
        response = ConversationConstructionReviewResponse.model_validate(result)
        if (
            response.session_id != kwargs["session_id"]
            or response.turn_id != kwargs["turn_id"]
            or (response.state == "prepared") != (response.review is not None)
        ):
            raise ValueError
    except ValueError:
        raise_error(503, "Response-filter review is unavailable.")
    return JSONResponse(response.model_dump(mode="json"), headers=NO_STORE_HEADERS)
