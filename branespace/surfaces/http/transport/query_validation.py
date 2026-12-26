from __future__ import annotations

from fastapi import HTTPException, Request

from branespace.surfaces.http.transport.no_store import raise_http_error


def require_unpadded_query_string(field_name: str, value: str) -> str:
    if not value or value != value.strip():
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be empty or padded.",
        )
    return value


def require_optional_unique_query_value(request: Request, name: str) -> str | None:
    values = request.query_params.getlist(name)
    if len(values) > 1:
        raise_http_error(422, f"{name} must be supplied at most once.")
    return None if not values else values[0]


def require_integer_query(
    request: Request,
    name: str,
    *,
    default: int,
    maximum: int,
) -> int:
    raw_value = require_optional_unique_query_value(request, name)
    if raw_value is None:
        return default
    if (
        not raw_value
        or len(raw_value) > len(str(maximum))
        or not raw_value.isascii()
        or not raw_value.isdecimal()
    ):
        raise_http_error(422, f"{name} must be an integer.")
    value = int(raw_value)
    if not 1 <= value <= maximum:
        raise_http_error(422, f"{name} must be between 1 and {maximum}.")
    return value
