from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    to_json_compatible,
)

_IDENTIFIER_PATTERN = re.compile(
    r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*",
    re.ASCII,
)
_DIGEST_PATTERN = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
_MAX_IDENTIFIER_UTF8_BYTES = 255
_MAX_TEXT_UTF8_BYTES = 255


class ModelMultimodalEmbeddingAuthorityValidationError(ValueError):
    """Raised when a closed multimodal embedding binding or scope is invalid."""


def json_object(value: Any, field_name: str) -> dict[str, Any]:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            f"{field_name} must be a JSON object."
        ) from exc
    if not isinstance(compatible, dict):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            f"{field_name} must be a JSON object."
        )
    return compatible


def json_array(value: Any, field_name: str) -> list[Any]:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            f"{field_name} must be a JSON array."
        ) from exc
    if not isinstance(compatible, list):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            f"{field_name} must be a JSON array."
        )
    return compatible


def exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if frozenset(value) != expected:
        raise ModelMultimodalEmbeddingAuthorityValidationError(f"{field_name} fields are invalid.")


def schema_version(value: Any, expected: int, field_name: str) -> None:
    if type(value) is not int or value != expected:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            f"{field_name} schema version is unsupported."
        )


def literal(field_name: str, value: Any, expected: str) -> None:
    if type(value) is not str or value != expected:
        raise ModelMultimodalEmbeddingAuthorityValidationError(f"{field_name} is invalid.")


def identifier(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or _IDENTIFIER_PATTERN.fullmatch(value) is None
        or len(value.encode("utf-8")) > _MAX_IDENTIFIER_UTF8_BYTES
    ):
        raise ModelMultimodalEmbeddingAuthorityValidationError(f"{field_name} is invalid.")
    return value


def bounded_text(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or "\x00" in value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > _MAX_TEXT_UTF8_BYTES
    ):
        raise ModelMultimodalEmbeddingAuthorityValidationError(f"{field_name} is invalid.")
    return value


def digest(field_name: str, value: Any) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise ModelMultimodalEmbeddingAuthorityValidationError(f"{field_name} is invalid.")
    return value


def canonical_uuid(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = uuid.UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if parsed.variant != uuid.RFC_4122 or str(parsed) != value:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    return value
