from __future__ import annotations

from fastapi import HTTPException

from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyValidationError,
    validate_idempotency_key,
)


def require_idempotency_key(field_name: str, value: str | None) -> str:
    if not isinstance(value, str):
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be missing, empty, padded, too long, or secret-shaped.",
        )
    try:
        return validate_idempotency_key(value)
    except CommandIdempotencyValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be missing, empty, padded, too long, or secret-shaped.",
        ) from exc
