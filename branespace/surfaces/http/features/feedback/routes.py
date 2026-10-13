from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.substrate.feedback import FeedbackCommand
from branespace.kernel.ports.substrate.feedback import FeedbackUnavailable
from branespace.kernel.services.feedback import FeedbackConflict
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.relevance.spatial_semantic_neighborhoods.routes import (
    require_authority,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

router = APIRouter(prefix="/api/v1/feedback", tags=["feedback"])
_HEADERS = {"Cache-Control": "no-store"}


async def _command(request: Request) -> FeedbackCommand:
    payload = await parse_bounded_json_body(
        request, maximum_bytes=8_192, reject_duplicate_keys=True
    )
    try:
        if type(payload) is not dict or "actor_id" in payload:
            raise ValueError
        return FeedbackCommand.from_payload({**payload, "actor_id": "local.node.operator"})
    except TypeError, ValueError, KeyError, AttributeError:
        raise HTTPException(422, "Feedback command is invalid.", headers=_HEADERS) from None


@router.post("/inspect")
async def inspect_feedback(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    command = await _command(request)
    if services.feedback_endpoint is None:
        raise HTTPException(503, "Feedback is unavailable.", headers=_HEADERS)
    try:
        result = await run_in_threadpool(services.feedback_endpoint.inspect, command)
    except FeedbackUnavailable:
        raise HTTPException(503, "Feedback is unavailable.", headers=_HEADERS) from None
    except ValueError:
        raise HTTPException(422, "Feedback was rejected.", headers=_HEADERS) from None
    return JSONResponse(result, headers=_HEADERS)


@router.post("/assessments")
async def record_feedback(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    command = await _command(request)
    if services.feedback_endpoint is None:
        raise HTTPException(503, "Feedback is unavailable.", headers=_HEADERS)
    try:
        result = await run_in_threadpool(services.feedback_endpoint.record, command)
    except FeedbackUnavailable:
        raise HTTPException(503, "Feedback is unavailable.", headers=_HEADERS) from None
    except FeedbackConflict:
        raise HTTPException(
            409, "Feedback changed; refresh the particle.", headers=_HEADERS
        ) from None
    except ValueError:
        raise HTTPException(422, "Feedback was rejected.", headers=_HEADERS) from None
    return JSONResponse(result, headers=_HEADERS)
