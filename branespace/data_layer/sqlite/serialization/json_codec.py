from __future__ import annotations

import json
from typing import Any

from branespace.kernel.domain.json_values import JsonValueValidationError, to_json_compatible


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
        return json.loads(value_json)
    except json.JSONDecodeError as exc:
        raise JsonCodecError("value must be valid JSON.") from exc
