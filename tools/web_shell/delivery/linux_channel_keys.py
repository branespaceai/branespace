"""Read independently selected public application-repository signing pins."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from branespace.app.runtime.inspection.application_updates import _origin
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError


def channel_origin(
    channel: str, fingerprint: str, pins: Path | None, expected_sha256: str | None
) -> str | None:
    """Return the approved origin for this signer before opening its key home."""
    if channel not in {"staging", "production"}:
        raise ReleaseValidationError("Unknown Linux repository channel")
    if channel == "staging" and pins is None and expected_sha256 is None:
        return None
    if pins is None or re.fullmatch(r"[0-9a-f]{64}", expected_sha256 or "") is None:
        raise ReleaseValidationError("Select channel pins and their independently obtained SHA-256")
    data = read_regular_input(pins, label="Linux channel signing pins")
    if len(data) > 4096 or hashlib.sha256(data).hexdigest() != expected_sha256:
        raise ReleaseValidationError("Linux channel signing pins differ from the selected digest")
    try:
        channels = json.loads(data, object_pairs_hook=json_object_without_duplicate_keys)
        if type(channels) is not dict or set(channels) != {"staging", "production"}:
            raise ValueError
        for entry in channels.values():
            if type(entry) is not dict or set(entry) != {"fingerprint", "origin"}:
                raise ValueError
            if re.fullmatch(r"(?:[A-F0-9]{40}|[A-F0-9]{64})", entry["fingerprint"]) is None:
                raise ValueError
            _origin(entry["origin"])
        if channels["staging"]["fingerprint"] == channels["production"]["fingerprint"]:
            raise ValueError
        selected = channels[channel]
        if selected["fingerprint"] != fingerprint:
            raise ValueError
        return selected["origin"]
    except TypeError, ValueError, RecursionError:
        raise ReleaseValidationError(
            "Channel origin or independent signing identities differ"
        ) from None
