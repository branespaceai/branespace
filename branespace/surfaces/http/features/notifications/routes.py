from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.relevance.spatial_semantic_neighborhoods.routes import (
    require_authority,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

from .contracts import (
    NotificationCenterInvalidRequest,
    NotificationCenterNotFound,
    NotificationCenterUnavailable,
)

router = APIRouter(prefix="/api/v1", tags=["notifications"])
HEADERS = {"Cache-Control": "no-store"}


@router.get("/notifications")
async def list_notifications(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    limit = _page(request, {"limit", "before", "include_dismissed", "attention"})
    before = request.query_params.get("before")
    if before is not None and (
        not before.isascii()
        or not before.isdecimal()
        or before.startswith("0")
        or len(before) > 16
        or not 1 <= int(before) <= 9_007_199_254_740_991
    ):
        _invalid()
    dismissed = request.query_params.get("include_dismissed", "false")
    if dismissed not in {"true", "false"}:
        _invalid()
    attention = request.query_params.get("attention")
    if attention not in {None, "unread", "dismissed"}:
        _invalid()
    endpoint = _endpoint(services)
    return await _response(
        endpoint.notifications,
        limit=limit,
        before=before,
        include_dismissed=dismissed == "true",
        attention_filter=attention,
    )


@router.post("/notifications/{notification_id}/attention")
async def set_notification_attention(
    notification_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    if request.query_params:
        _invalid()
    try:
        if str(UUID(notification_id)) != notification_id:
            _invalid()
    except ValueError:
        _invalid()
    payload = await parse_bounded_json_body(
        request, maximum_bytes=1_024, reject_duplicate_keys=True, headers=HEADERS
    )
    if (
        type(payload) is not dict
        or set(payload) != {"action"}
        or type(payload["action"]) is not str
        or payload["action"] not in {"read", "dismiss"}
    ):
        _invalid()
    return await _response(
        _endpoint(services).attention, notification_id=notification_id, action=payload["action"]
    )


@router.get("/background-work")
async def list_background_work(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    limit = _page(request, {"limit", "cursor"})
    cursor = request.query_params.get("cursor")
    if cursor is not None and (
        not 1 <= len(cursor) <= 1_024
        or not cursor.isascii()
        or any(ord(char) < 33 or ord(char) == 127 for char in cursor)
    ):
        _invalid()
    return await _response(_endpoint(services).background_work, limit=limit, cursor=cursor)


@router.post("/notifications/attention")
async def set_notification_attention_batch(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    if request.query_params:
        _invalid()
    payload = await parse_bounded_json_body(
        request, maximum_bytes=1_024, reject_duplicate_keys=True, headers=HEADERS
    )
    if (
        type(payload) is not dict
        or set(payload) != {"action", "through_revision", "before"}
        or type(payload["action"]) is not str
        or payload["action"] not in {"read", "dismiss"}
        or type(payload["through_revision"]) is not int
        or not 0 <= payload["through_revision"] < 2**53
    ):
        _invalid()
    before = payload["before"]
    if before is not None and (
        type(before) is not str
        or not before.isascii()
        or not before.isdecimal()
        or before.startswith("0")
        or len(before) > 16
        or not 1 <= int(before) <= payload["through_revision"]
    ):
        _invalid()
    return await _response(_endpoint(services).attention_batch, **payload)


def _page(request: Request, allowed: set[str]) -> int:
    query = request.query_params
    if any(key not in allowed or len(query.getlist(key)) != 1 for key in query):
        _invalid()
    limit = query.get("limit", "50")
    if not limit.isascii() or not limit.isdecimal() or len(limit) > 3 or not 1 <= int(limit) <= 100:
        _invalid()
    return int(limit)


def _endpoint(services: HttpServices):
    if services.notification_center_endpoint is None:
        raise HTTPException(503, "Notification Center is unavailable.", headers=HEADERS)
    return services.notification_center_endpoint


def _invalid() -> None:
    raise HTTPException(422, "Notification Center request is invalid.", headers=HEADERS)


async def _response(operation, **kwargs) -> JSONResponse:
    try:
        projection = await run_in_threadpool(operation, **kwargs)
    except NotificationCenterInvalidRequest:
        _invalid()
    except NotificationCenterNotFound:
        raise HTTPException(404, "Notification was not found.", headers=HEADERS) from None
    except NotificationCenterUnavailable:
        raise HTTPException(503, "Notification Center is unavailable.", headers=HEADERS) from None
    return JSONResponse(projection, headers=HEADERS)
