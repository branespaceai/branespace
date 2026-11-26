from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from branespace.kernel.domain.substrate.operational_failures import identity, reporting_gap_id
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.relevance.spatial_semantic_neighborhoods.routes import (
    require_authority,
)
from branespace.surfaces.http.transport.request_validation import parse_bounded_json_body

from .contracts import (
    OperationalEndpoint,
    OperationalNotFound,
    OperationalRequestConflict,
    OperationalUnavailable,
)

router = APIRouter(prefix="/api/v1", tags=["operational"])
NO_STORE_HEADERS = {"Cache-Control": "no-store"}
MAX_REQUEST_BYTES = 4_096
MAX_SAFE_INTEGER = 9_007_199_254_740_991


@router.post("/operational-status/reporting-gap/acknowledge")
async def acknowledge_reporting_gap(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    if request.query_params:
        raise HTTPException(422, "Reporting acknowledgement is invalid.", headers=NO_STORE_HEADERS)
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_REQUEST_BYTES,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    try:
        if type(payload) is not dict or set(payload) != {"gap_id", "history_digest"}:
            raise ValueError
        reporting_gap_id(payload["gap_id"])
        reporting_gap_id(payload["history_digest"])
    except ValueError:
        raise HTTPException(
            422, "Reporting acknowledgement is invalid.", headers=NO_STORE_HEADERS
        ) from None
    try:
        projection = await run_in_threadpool(
            _endpoint(services).acknowledge_reporting_gap, **payload
        )
    except OperationalRequestConflict:
        raise HTTPException(
            409, "Reporting changed; refresh before acknowledging.", headers=NO_STORE_HEADERS
        ) from None
    except OperationalUnavailable:
        raise HTTPException(
            503, "Current reporting could not be verified.", headers=NO_STORE_HEADERS
        ) from None
    return JSONResponse(projection, headers=NO_STORE_HEADERS)


@router.get("/operational-status")
async def get_operational_status(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    after, limit = _page(request)
    try:
        projection = await run_in_threadpool(_endpoint(services).status, after=after, limit=limit)
    except OperationalRequestConflict:
        raise HTTPException(
            409, "Operational status changed; refresh it.", headers=NO_STORE_HEADERS
        ) from None
    except OperationalUnavailable as error:
        raise HTTPException(503, error.reason, headers=NO_STORE_HEADERS) from None
    return JSONResponse(projection, headers=NO_STORE_HEADERS)


@router.get("/operational-failures/{failure_id}/history")
async def get_operational_failure_history(
    failure_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    _identifier(failure_id)
    after, limit = _page(request)
    if after and (
        not after.isascii()
        or not after.isdecimal()
        or len(after) > 16
        or int(after) > MAX_SAFE_INTEGER
    ):
        raise HTTPException(422, "Failure history cursor is invalid.", headers=NO_STORE_HEADERS)
    try:
        projection = await run_in_threadpool(
            _endpoint(services).history, failure_id=failure_id, after=after, limit=limit
        )
    except OperationalNotFound:
        raise HTTPException(
            404, "Operational failure was not found.", headers=NO_STORE_HEADERS
        ) from None
    except OperationalRequestConflict:
        raise HTTPException(
            409, "Failure history changed; refresh it.", headers=NO_STORE_HEADERS
        ) from None
    except OperationalUnavailable:
        raise HTTPException(
            503, "Failure history is unavailable.", headers=NO_STORE_HEADERS
        ) from None
    return JSONResponse(projection, headers=NO_STORE_HEADERS)


@router.post("/operational-failures/{failure_id}/actions")
async def post_operational_failure_action(
    failure_id: str,
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    _identifier(failure_id)
    if request.query_params:
        raise HTTPException(422, "Recovery query parameters are invalid.", headers=NO_STORE_HEADERS)
    payload = await parse_bounded_json_body(
        request,
        maximum_bytes=MAX_REQUEST_BYTES,
        reject_duplicate_keys=True,
        headers=NO_STORE_HEADERS,
    )
    if type(payload) is not dict or set(payload) != {
        "action_id",
        "expected_revision",
        "request_id",
    }:
        raise HTTPException(422, "Recovery request is invalid.", headers=NO_STORE_HEADERS)
    _identifier(payload["action_id"])
    _identifier(payload["request_id"])
    verifier = services.local_http_command_authority_verifier
    try:
        collision = verifier.idempotency_key_collides_with_authority(
            idempotency_key=payload["request_id"]
        )
        if type(collision) is not bool:
            raise TypeError
    except Exception:
        raise HTTPException(
            503, "Recovery authority is unavailable.", headers=NO_STORE_HEADERS
        ) from None
    if collision:
        raise HTTPException(422, "Recovery request identity is invalid.", headers=NO_STORE_HEADERS)
    revision = payload["expected_revision"]
    if type(revision) is not int or not 1 <= revision <= MAX_SAFE_INTEGER:
        raise HTTPException(422, "Recovery revision is invalid.", headers=NO_STORE_HEADERS)
    try:
        projection = await run_in_threadpool(
            _endpoint(services).recover,
            failure_id=failure_id,
            action_id=payload["action_id"],
            expected_revision=revision,
            request_id=payload["request_id"],
        )
    except OperationalNotFound:
        raise HTTPException(
            404, "Operational failure was not found.", headers=NO_STORE_HEADERS
        ) from None
    except OperationalRequestConflict:
        raise HTTPException(
            409, "Failure or action changed; refresh it.", headers=NO_STORE_HEADERS
        ) from None
    except OperationalUnavailable:
        raise HTTPException(
            503,
            "Recovery is unavailable; inspect the failure before another request.",
            headers=NO_STORE_HEADERS,
        ) from None
    return JSONResponse(projection, headers=NO_STORE_HEADERS)


def _endpoint(services: HttpServices) -> OperationalEndpoint:
    if services.operational_endpoint is None:
        raise OperationalUnavailable
    return services.operational_endpoint


def _identifier(value: object) -> None:
    if (
        type(value) is not str
        or not 1 <= len(value) <= 256
        or value != value.strip()
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise HTTPException(422, "Operational identifier is invalid.", headers=NO_STORE_HEADERS)
    try:
        identity(value)
    except ValueError:
        raise HTTPException(
            422, "Operational identifier is invalid.", headers=NO_STORE_HEADERS
        ) from None


def _page(request: Request) -> tuple[str, int]:
    query = request.query_params
    if any(key not in {"after", "limit"} or len(query.getlist(key)) != 1 for key in query):
        raise HTTPException(422, "Operational query is invalid.", headers=NO_STORE_HEADERS)
    after = query.get("after", "")
    limit_text = query.get("limit", "50")
    if (
        len(after) > 512
        or after != after.strip()
        or any(ord(character) < 32 or ord(character) == 127 for character in after)
        or not limit_text.isascii()
        or not limit_text.isdecimal()
        or len(limit_text) > 3
        or not 1 <= int(limit_text) <= 100
    ):
        raise HTTPException(422, "Operational query is invalid.", headers=NO_STORE_HEADERS)
    if after:
        try:
            identity(after)
        except ValueError:
            raise HTTPException(
                422, "Operational cursor is invalid.", headers=NO_STORE_HEADERS
            ) from None
    return after, int(limit_text)
