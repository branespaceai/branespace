"""Capture the same desktop dependencies on ARM64, including two separately built wheels."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import _locked_coordinates
from tools.web_shell.windows.preparation.python_input import require_pe_image

_BUILT = {"cryptography", "psycopg-binary"}


def selected_lock(supplied: Path, expected_sha256: str, original: bytes) -> bytes:
    raw = read_regular_input(supplied, label="selected ARM64 dependency lock")
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ReleaseValidationError("The complete native ARM64 dependency lock needs an exact pin")
    baseline = _locked_coordinates(original, include_bundled_pip=False)
    selected = _locked_coordinates(raw, include_bundled_pip=False)
    published = json.loads(Path(__file__).with_name("public-wheels.json").read_bytes())
    if set(selected) != set(baseline) or not (set(published) | _BUILT).issubset(selected):
        raise ReleaseValidationError("ARM64 must contain every selected Windows desktop dependency")
    for name, (version, filename, digest, url) in selected.items():
        if version != baseline[name][0]:
            raise ReleaseValidationError("An ARM64 dependency version differs from the desktop")
        if name in published:
            if published[name] != dict(version=version, filename=filename, sha256=digest, url=url):
                raise ReleaseValidationError("ARM64 dependency differs from the public wheel pin")
        elif name in _BUILT:
            expected = baseline[name][1].removesuffix("-win_amd64.whl") + "-win_arm64.whl"
            if filename != expected:
                raise ReleaseValidationError("The native wheel must retain its selected Python ABI")
        elif not filename.endswith("-none-any.whl") or selected[name] != baseline[name]:
            raise ReleaseValidationError("The selected platform-neutral dependency changed")
    return raw


def capture_native_wheel(path: Path, expected: str) -> bytes:
    raw = read_regular_input(path, label="selected local ARM64 wheel")
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ReleaseValidationError("The input wheel differs from the selected ARM64 bytes")
    if not path.name.endswith("-win_arm64.whl"):
        return raw  # The exact universal distributions are pinned independently.
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        images = [
            entry
            for entry in archive.infolist()
            if entry.filename.lower().endswith((".pyd", ".dll", ".exe"))
        ]
        if not images or any(entry.file_size > 256 * 1024 * 1024 for entry in images):
            raise ReleaseValidationError(
                "ARM64 wheel native image inventory is missing or oversized"
            )
        for entry in images:
            require_pe_image(
                archive.read(entry),
                machine=0xAA64,
                executable=entry.filename.lower().endswith(".exe"),
            )
    return raw
