"""Canonical binary signing frames authored only by Core."""

from __future__ import annotations

import re
import struct
from collections.abc import Iterable

SIGNING_FRAME_MAGIC = b"BRANESPACE-SHELL-BINDING-V2\0"
SIGNING_FRAME_VERSION = 2
SIGNING_INPUT_SCHEMA = "shell.browser_binding.signing_input.v2"
SIGNING_FRAME_MAX_BYTES = 16_384

_FIELD_NAME = re.compile(r"^[a-z][a-z0-9_]*$", re.ASCII)


def build_signing_frame(fields: Iterable[tuple[str, bytes]]) -> bytes:
    exact = tuple(fields)
    if not exact or len(exact) > 64:
        raise ValueError("signing frame field count is invalid.")
    names: set[str] = set()
    encoded_fields: list[bytes] = []
    for name, value in exact:
        if (
            type(name) is not str
            or _FIELD_NAME.fullmatch(name) is None
            or name in names
            or type(value) is not bytes
            or len(value) > SIGNING_FRAME_MAX_BYTES
        ):
            raise ValueError("signing frame field is invalid.")
        name_bytes = name.encode("ascii")
        names.add(name)
        encoded_fields.append(
            struct.pack(">H", len(name_bytes)) + name_bytes + struct.pack(">I", len(value)) + value
        )
    frame = (
        SIGNING_FRAME_MAGIC
        + struct.pack(">H", SIGNING_FRAME_VERSION)
        + struct.pack(">H", len(exact))
        + b"".join(encoded_fields)
    )
    if len(frame) > SIGNING_FRAME_MAX_BYTES:
        raise ValueError("signing frame exceeds its byte limit.")
    return frame


__all__ = (
    "SIGNING_FRAME_MAGIC",
    "SIGNING_FRAME_MAX_BYTES",
    "SIGNING_FRAME_VERSION",
    "SIGNING_INPUT_SCHEMA",
    "build_signing_frame",
)
