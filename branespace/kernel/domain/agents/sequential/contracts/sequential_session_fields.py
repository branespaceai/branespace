"""Closed scalar and JSON field validation for sequential session metadata."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from uuid import RFC_4122, UUID

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    to_json_compatible,
)

_SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
_HMAC_SHA256_PATTERN = re.compile(r"hmac-sha256:[0-9a-f]{64}", re.ASCII)
_MAX_TEXT_UTF8_BYTES = 255


class SequentialAgentSessionMetadataValidationError(ValueError):
    """Raised when content-free sequential session metadata is not exact."""


def _json_object(value: Any, label: str) -> dict[str, Any]:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise SequentialAgentSessionMetadataValidationError(
            f"{label} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise SequentialAgentSessionMetadataValidationError(f"{label} must be an object.")
    return compatible


def _require_exact_fields(value: Mapping[str, Any], fields: frozenset[str], label: str) -> None:
    if set(value) != fields:
        raise SequentialAgentSessionMetadataValidationError(f"{label} fields are not exact.")


def _require_literal(field_name: str, value: Any, expected: str) -> str:
    if type(value) is not str or value != expected:
        raise SequentialAgentSessionMetadataValidationError(f"{field_name} must be {expected}.")
    return value


def _require_version(value: Any) -> int:
    if type(value) is not int or value != 1:
        raise SequentialAgentSessionMetadataValidationError("schema_version must be 1.")
    return value


def _require_text(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or "\x00" in value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > _MAX_TEXT_UTF8_BYTES
    ):
        raise SequentialAgentSessionMetadataValidationError(f"{field_name} is invalid.")
    return value


def _require_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise SequentialAgentSessionMetadataValidationError(
            f"{field_name} must be a canonical SHA-256 digest."
        )
    return value


def _require_hmac_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _HMAC_SHA256_PATTERN.fullmatch(value) is None:
        raise SequentialAgentSessionMetadataValidationError(
            f"{field_name} must be a canonical HMAC-SHA-256 commitment."
        )
    return value


def _require_uuid(field_name: str, value: Any) -> str:
    message = f"{field_name} must be a canonical RFC 4122 UUID."
    if type(value) is not str:
        raise SequentialAgentSessionMetadataValidationError(message)
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SequentialAgentSessionMetadataValidationError(message) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise SequentialAgentSessionMetadataValidationError(message)
    return value


def _require_contract_identity(
    *,
    payload: Mapping[str, Any],
    prefix: str,
    steward: str,
    contract_id: str,
    digest: str,
) -> None:
    _require_literal(f"{prefix}_steward_plugin_id", payload[f"{prefix}_steward_plugin_id"], steward)
    identity_stem = f"{prefix}_contract" if "sidecar" in prefix else prefix
    _require_literal(f"{identity_stem}_id", payload[f"{identity_stem}_id"], contract_id)
    _require_literal(f"{identity_stem}_digest", payload[f"{identity_stem}_digest"], digest)
