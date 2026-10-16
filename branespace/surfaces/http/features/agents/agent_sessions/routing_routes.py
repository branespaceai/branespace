"""Authenticated submit/read/cancel controls for one routing receipt."""

from typing import Annotated

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.application.update_admission import update_continuation
from branespace.surfaces.http.features.agents.agent_runs.sequential.routes import (
    NO_STORE_HEADERS,
    raise_http_error,
    require_authority,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body
from branespace.surfaces.http.transport.trusted_shell_headers import (
    require_exact_presenter_session_id,
    require_shell_origin,
)

from .routes import require_exact_idempotency_key
from .routing_contracts import (
    RoutingSubmissionNotFound,
    RoutingSubmissionRejected,
    RoutingSubmissionUnavailable,
)
from .routing_schemas import RoutingSubmissionResponse, RoutingTurnSubmitRequest
from .schemas import AgentSessionTurnSubmissionResponse

router = APIRouter(tags=["agent-routing"])


async def _call(callback, **kwargs):
    try:
        return await run_in_threadpool(callback, **kwargs)
    except RoutingSubmissionNotFound:
        raise_http_error(404, "Routing submission was not found.")
    except RoutingSubmissionRejected:
        raise_http_error(409, "Routing submission conflicts with current state.")
    except RoutingSubmissionUnavailable:
        raise_http_error(
            503, "Routing submission is unavailable; inspect its receipt before retrying."
        )


async def _controls(request, services):
    endpoint = services.routing_submission_endpoint
    if endpoint is None:
        raise_http_error(503, "Routing submissions are unavailable.")
    surface = await _call(
        endpoint.require_surface,
        authority_scope=require_authority(
            services, request.headers.getlist("Authorization") or None
        ),
        shell_origin=require_shell_origin(
            request.headers.getlist("Origin") or None, required=request.method != "GET"
        ),
        presenter_session_id=require_exact_presenter_session_id(
            request.headers.getlist("Branespace-Presenter-Session-Id") or None
        ),
    )
    return endpoint, surface


def _response(value, session_id, status=200):
    try:
        data = dict(value)
        if data["submission"] is not None:
            data["submission"] = AgentSessionTurnSubmissionResponse.from_projection(
                data["submission"]
            )
        response = RoutingSubmissionResponse(**data)
        if response.session_id != session_id:
            raise ValueError
    except Exception:
        raise_http_error(503, "Routing receipt could not be validated.")
    return JSONResponse(
        response.model_dump(mode="json"), status_code=status, headers=NO_STORE_HEADERS
    )


@router.post("/api/v1/agent-sessions/{session_id}/routing-turns")
async def submit_routing_turn(
    session_id: str, request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _controls(request, services)
    if request.query_params:
        raise_http_error(422, "Routing submission does not accept query parameters.")
    try:
        body = RoutingTurnSubmitRequest.model_validate(
            await parse_bounded_json_body(
                request, maximum_bytes=2_000_000, reject_duplicate_keys=True
            )
        )
    except Exception:
        raise_http_error(422, "Routing submission is invalid.")
    values = body.model_dump(exclude={"preset_id", "goal"})
    result = await _call(
        endpoint.submit,
        **surface,
        session_id=session_id,
        router_profile_id=body.preset_id,
        text_blocks=tuple(item.text for item in body.goal),
        idempotency_key=require_exact_idempotency_key(
            services, request.headers.getlist("Idempotency-Key") or None
        ),
        **values,
    )
    return _response(result, session_id, 202)


@router.get("/api/v1/agent-sessions/{session_id}/routing-turns/submission")
async def routing_submission(
    session_id: str, request: Request, services: Annotated[HttpServices, Depends(get_http_services)]
):
    endpoint, surface = await _controls(request, services)
    if request.query_params or await request.body():
        raise_http_error(422, "Routing receipt request is invalid.")
    value = await _call(
        endpoint.read_submission,
        **surface,
        session_id=session_id,
        idempotency_key=require_exact_idempotency_key(
            services,
            request.headers.getlist("Idempotency-Key") or None,
            pending_input_receipt=True,
        ),
    )
    return _response(value, session_id)


@router.post("/api/v1/agent-sessions/{session_id}/routing-turns/{attempt_id}/cancel")
@update_continuation
async def cancel_routing_submission(
    session_id: str,
    attempt_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
):
    endpoint, surface = await _controls(request, services)
    if request.query_params or await request.body():
        raise_http_error(422, "Routing cancellation request is invalid.")
    value = await _call(
        endpoint.cancel,
        **surface,
        session_id=session_id,
        attempt_id=attempt_id,
        idempotency_key=require_exact_idempotency_key(
            services, request.headers.getlist("Idempotency-Key") or None
        ),
    )
    return _response(value, session_id, 202)


@router.get("/api/v1/agent-sessions/{session_id}/turns/{turn_id}/routing")
async def turn_routing_provenance(
    session_id: str,
    turn_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
):
    endpoint, surface = await _controls(request, services)
    if request.query_params or await request.body():
        raise_http_error(422, "Routing provenance request is invalid.")
    value = await _call(endpoint.for_turn, **surface, session_id=session_id, turn_id=turn_id)
    return _response(value, session_id)
