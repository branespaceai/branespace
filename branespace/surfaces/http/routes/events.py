from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.events import EventListResponse

router = APIRouter(prefix="/api/v1", tags=["events"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
DEFAULT_AFTER_SEQUENCE = 0
DEFAULT_EVENT_LIMIT = 50
MAX_EVENT_LIMIT = 100
MAX_SQLITE_INTEGER = 2**63 - 1


@router.get("/events", response_model=EventListResponse)
def get_events(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    after_sequence = require_query_integer(
        request,
        field_name="after_sequence",
        default=DEFAULT_AFTER_SEQUENCE,
        minimum=0,
        maximum=MAX_SQLITE_INTEGER,
    )
    limit = require_query_integer(
        request,
        field_name="limit",
        default=DEFAULT_EVENT_LIMIT,
        minimum=1,
        maximum=MAX_EVENT_LIMIT,
    )
    reader = services.event_ledger_reader
    if reader is None:
        raise_http_error(503, "Event ledger service was not configured.")
    response = EventListResponse.from_projection(
        reader.list_events(after_sequence=after_sequence, limit=limit)
    )
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


def require_authority(services: HttpServices, authorization: str | None) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(
            503,
            "Local HTTP command authority verifier was not configured.",
        )
    authority = verifier.verify(authorization_header=authorization)
    if not authority.allowed:
        raise_http_error(401, authority.reason)
    if authority.authority_scope is None:
        raise_http_error(
            503,
            "Local HTTP command authority scope was not configured.",
        )
    return authority.authority_scope


def require_query_integer(
    request: Request,
    *,
    field_name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    raw_values = request.query_params.getlist(field_name)
    if not raw_values:
        return default
    if len(raw_values) != 1:
        raise_http_error(422, f"{field_name} must be supplied at most once.")
    raw_value = raw_values[0]
    if not raw_value or len(raw_value) > 19 or not raw_value.isascii() or not raw_value.isdecimal():
        raise_http_error(422, f"{field_name} must be an integer.")
    value = int(raw_value)
    if not minimum <= value <= maximum:
        raise_http_error(
            422,
            f"{field_name} must be between {minimum} and {maximum}.",
        )
    return value


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )
