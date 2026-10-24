"""Read the existing canonical Windows payload manifest as inert recipe data."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input

_FIELDS = (
    "schema",
    "version",
    "architecture",
    "compatibility_sha256",
    "archive_sha256",
    "archive_bytes",
    "installer_sha256",
    "installer_bytes",
)


def capture_manifest(path: Path, selection: dict) -> bytes:
    """Require independently selected release coordinates before writing a recipe."""
    raw = read_regular_input(path, label="Chocolatey payload manifest")
    if not 1 <= len(raw) <= 4096:
        raise ValueError("The payload manifest exceeds its bound")
    try:
        value = json.loads(raw)
        if (
            not isinstance(value, dict)
            or tuple(value) != _FIELDS
            or raw != (json.dumps(value, separators=(",", ":")) + "\n").encode("ascii")
            or value["schema"] != "branespace.windows_download.v1"
            or any(
                value[key] != selection[key]
                for key in (
                    "version",
                    "architecture",
                    "compatibility_sha256",
                    "archive_sha256",
                    "archive_bytes",
                )
            )
            or type(value["archive_bytes"]) is not int
            or type(value["installer_bytes"]) is not int
            or not 1 <= value["installer_bytes"] <= 64 * 1024**2
            or type(value["installer_sha256"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", value["installer_sha256"]) is None
        ):
            raise ValueError
    except KeyError, TypeError, ValueError, UnicodeError:
        raise ValueError("The payload manifest differs from the selected recipe release") from None
    return raw
