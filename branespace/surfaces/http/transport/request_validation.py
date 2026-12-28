from __future__ import annotations

import json

from fastapi import HTTPException, Request
from pydantic import BaseModel, ValidationError

from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
)

_ZERO_WIPE_BLOCK_SIZE = 65_536
_ZERO_WIPE_BLOCK = bytes(_ZERO_WIPE_BLOCK_SIZE)


def wipe_bytearray(buffer: bytearray) -> None:
    """Overwrite populated bytes in bounded blocks before clearing the buffer."""
    if not isinstance(buffer, bytearray):
        raise TypeError("buffer must be a bytearray.")
    length = len(buffer)
    if length:
        full_end = length - (length % _ZERO_WIPE_BLOCK_SIZE)
        with memoryview(buffer) as view:
            for offset in range(0, full_end, _ZERO_WIPE_BLOCK_SIZE):
                view[offset : offset + _ZERO_WIPE_BLOCK_SIZE] = _ZERO_WIPE_BLOCK
            if full_end < length:
                with memoryview(_ZERO_WIPE_BLOCK) as zeros:
                    view[full_end:length] = zeros[: length - full_end]
    buffer.clear()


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
        wipe_bytearray(body)


async def parse_bounded_model[RequestModel: BaseModel](
    request: Request,
    model: type[RequestModel],
    *,
    maximum_bytes: int,
    headers: dict[str, str],
) -> RequestModel:
    body = await parse_bounded_json_body(
        request,
        maximum_bytes=maximum_bytes,
        headers=headers,
    )
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=headers,
        ) from None


def validate_request_model[RequestModel: BaseModel](
    model: type[RequestModel],
    body: object,
    *,
    headers: dict[str, str] | None = None,
) -> RequestModel:
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=sanitized_validation_errors(exc),
            headers=headers,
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
