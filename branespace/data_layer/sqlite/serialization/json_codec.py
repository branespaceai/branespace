from __future__ import annotations

import json
from typing import Any


class JsonCodecError(ValueError):
    """Raised when a value cannot be encoded or decoded as canonical JSON."""


def encode_canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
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
