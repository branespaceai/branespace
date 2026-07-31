from __future__ import annotations

from fastapi import HTTPException, Request
from pydantic import ValidationError


def require_unpadded_request_string(
    field_name: str,
    value: str,
    *,
    headers: dict[str, str] | None = None,
) -> str:
    if not value or value != value.strip():
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be empty or padded.",
            headers=_copy_headers(headers),
        )
    return value


def require_optional_unpadded_request_string(
    field_name: str,
    value: str | None,
    *,
    headers: dict[str, str] | None = None,
) -> str | None:
    if value is None:
        return None
    return require_unpadded_request_string(field_name, value, headers=headers)


async def parse_json_body(
    request: Request,
    *,
    headers: dict[str, str] | None = None,
) -> object:
    try:
        return await request.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="Malformed JSON request body.",
            headers=_copy_headers(headers),
        ) from exc


def sanitized_validation_errors(exc: ValidationError) -> list[dict[str, object]]:
    return [
        {
            "type": str(error.get("type", "value_error")),
            "loc": sanitized_error_location(error),
            "msg": str(error.get("msg", "Invalid request body.")),
        }
        for error in exc.errors()
    ]


def sanitized_error_location(error: dict[str, object]) -> tuple[object, ...]:
    if error.get("type") == "extra_forbidden":
        return ("body", "extra")
    return tuple(error.get("loc", ()))


def _copy_headers(headers: dict[str, str] | None) -> dict[str, str] | None:
    return None if headers is None else dict(headers)
