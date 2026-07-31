from __future__ import annotations

import json
from typing import Any

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    json_object_without_duplicate_keys,
    to_json_compatible,
)


class JsonCodecError(ValueError):
    """Raised when a value cannot be encoded or decoded as canonical JSON."""


def encode_canonical_json(value: Any) -> str:
    try:
        compatible_value = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise JsonCodecError("value must be JSON-compatible.") from exc

    try:
        return json.dumps(
            compatible_value,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError) as exc:
        raise JsonCodecError("value must be JSON-serializable.") from exc


def decode_json(value_json: str) -> Any:
    try:
        value = json.loads(
            value_json,
            object_pairs_hook=json_object_without_duplicate_keys,
        )
    except (TypeError, ValueError, RecursionError) as exc:
        raise JsonCodecError("value must be valid JSON.") from exc
    try:
        return to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise JsonCodecError("value must be JSON-compatible.") from exc
