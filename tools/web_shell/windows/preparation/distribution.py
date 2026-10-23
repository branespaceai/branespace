"""Prepare owner-selected Windows update inputs before sealing an application."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from branespace.app.runtime.desktop import inputs
from branespace.app.runtime.desktop.files import DesktopServiceError, write_bytes
from branespace.app.runtime.inspection.application_updates import read_distribution
from tools.release_foundation.errors import ReleaseValidationError


def write_distribution(application: Path, configuration: dict) -> None:
    """Never derive a distribution or publisher policy from downloaded metadata."""
    if type(configuration) is not dict or set(configuration) != {
        "origin",
        "channel",
        "track",
        "installation_owner",
        "revision",
        "signer_sha256",
    }:
        raise ReleaseValidationError("Explicit Windows distribution and signer inputs are required")
    record_raw = inputs.read_bytes(application / "release/shell-compatibility.json")
    record = json.loads(record_raw)
    lock = inputs.read_json(application / "release/compatibility-lock.json")
    try:
        operating_system = record["envelope"]["operating_system"]
        if operating_system["name"] != "windows" or operating_system["architecture"] != "x86_64":
            raise ValueError
        value = {
            "schema": "branespace.application_distribution.v1",
            **configuration,
            "platform": "windows",
            "architecture": "x86_64",
            "version": lock["release"]["version"],
            "compatibility_sha256": "sha256:" + hashlib.sha256(record_raw).hexdigest(),
        }
    except KeyError, TypeError, ValueError:
        raise ReleaseValidationError(
            "The prepared application is not an exact Windows x64 release"
        ) from None
    # Like other preparation outputs, an invalid or partial result is retained
    # for inspection. Never overwrite it or let it qualify as a complete app.
    write_bytes(
        application / "distribution.json", (json.dumps(value, sort_keys=True) + "\n").encode()
    )
    try:
        read_distribution(application)
    except ValueError, OSError, DesktopServiceError:
        raise ReleaseValidationError(
            "Windows update inputs differ from the prepared release or signer policy"
        ) from None
