"""Small deterministic primitives shared by Web Shell artifact tooling."""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any


def stable_state(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def sha256(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"


def unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def reject_json_number(value: str) -> Any:
    raise ValueError(f"unsupported JSON number: {value}")


def parse_strict_json(text: str) -> object:
    return json.loads(
        text,
        object_pairs_hook=unique_json_object,
        parse_constant=reject_json_number,
        parse_float=reject_json_number,
    )
