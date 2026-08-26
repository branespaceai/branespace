from __future__ import annotations

import json

from fastapi import HTTPException, Request
from pydantic import ValidationError

from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
)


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


async def parse_bounded_json_body(
    request: Request,
    *,
    maximum_bytes: int,
    reject_duplicate_keys: bool = False,
    headers: dict[str, str] | None = None,
) -> object:
    if type(maximum_bytes) is not int or maximum_bytes < 1:
        raise ValueError("maximum_bytes must be a positive integer.")
    body = bytearray()
    try:
        try:
            async for chunk in request.stream():
                if type(chunk) is not bytes:
                    raise ValueError("request body chunk is invalid.")
                if len(body) + len(chunk) > maximum_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail="JSON request body is too large.",
                        headers=_copy_headers(headers),
                    )
                body.extend(chunk)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail="Malformed JSON request body.",
                headers=_copy_headers(headers),
            ) from exc
        if not body:
            raise HTTPException(
                status_code=400,
                detail="Malformed JSON request body.",
                headers=_copy_headers(headers),
            )
        try:
            return json.loads(
                bytes(body),
                object_pairs_hook=(
                    json_object_without_duplicate_keys if reject_duplicate_keys else None
                ),
            )
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise HTTPException(
                status_code=400,
                detail="Malformed JSON request body.",
                headers=_copy_headers(headers),
            ) from exc
    finally:
        for index in range(len(body)):
            body[index] = 0
        body.clear()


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
