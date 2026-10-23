"""Exact Windows desktop wheel bytes and pip output verification, without imports."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import (
    LockedWheel,
    _locked_coordinates,
    canonical_locked_wheels,
    locked_wheel_payloads,
    record_rows_bytes,
)
from tools.web_shell.windows.preparation.python_input import _path
from tools.web_shell.windows.preparation.tree import tree_paths


def capture_wheels(root: Path, lock: bytes) -> dict[str, LockedWheel]:
    """Pin every inert input before staging; filesystem paths grant no execution."""
    coordinates = _locked_coordinates(lock, include_bundled_pip=True)
    expected = {value[1] for value in coordinates.values()}
    if {path.name for path in root.iterdir()} != expected:
        raise ReleaseValidationError("Windows wheelhouse differs from its explicit lock")
    wheels = {}
    for name, (version, filename, digest, url) in coordinates.items():
        if _path(filename) != PurePosixPath(filename).name:
            raise ReleaseValidationError("Windows wheel filename is invalid")
        raw = read_regular_input(root / filename, label="locked Windows wheel")
        wheels[name] = LockedWheel(filename, version, digest, raw, url or None)
    return canonical_locked_wheels(wheels, expected={n: w.version for n, w in wheels.items()})


def wheel_payloads(wheels: Mapping[str, LockedWheel]) -> dict[str, tuple[str, dict[str, bytes]]]:
    checked = canonical_locked_wheels(wheels, expected={n: w.version for n, w in wheels.items()})
    result, all_files = {}, {}
    for name, wheel in checked.items():
        dist_info, payloads = locked_wheel_payloads(wheel, distribution=name)
        for path in payloads:
            first = PurePosixPath(path).parts[0].lower()
            if (
                path in all_files
                or path.lower().endswith((".pth", "._pth", ".pyc"))
                or first in {"sitecustomize", "usercustomize", "pyvenv.cfg", "bin"}
                or first.startswith(("sitecustomize.", "usercustomize."))
            ):
                raise ReleaseValidationError(
                    "Windows wheel payload is conflicting or customizes startup"
                )
        all_files.update(payloads)
        result[name] = (dist_info, dict(payloads))
    tree_paths(all_files)
    return result


def _digest(raw: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()


def verify_installation(
    contents: dict[str, bytes | None], wheels: Mapping[str, LockedWheel]
) -> dict[str, bytes]:
    """Authenticate all pip payloads/RECORD claims; discard only generated launchers.

    Pip's --target output may contain a bin directory of console wrappers. They
    must be exclusively RECORD-owned and current before removal. Branespace uses
    its own native launchers, so build-path-dependent wrappers are never shipped.
    """
    tree_paths(contents)
    files = {name: raw for name, raw in contents.items() if raw is not None}
    directories = {name for name, raw in contents.items() if raw is None}
    if directories != tree_paths(files):
        raise ReleaseValidationError("Windows pip output contains an undeclared directory")
    retained, claimed = {}, set()
    for dist_info, payloads in wheel_payloads(wheels).values():
        record = f"{dist_info}/RECORD"
        if record not in files:
            raise ReleaseValidationError("Windows pip output has no distribution RECORD")
        rows = record_rows_bytes(files[record])
        owned, keep = set(), []
        for path, digest, size in rows:
            # CPython's pinned home scheme uses lib/python and bin. Pip
            # relocates both into --target but retains these original RECORD paths.
            canonical = _path(
                "bin/" + path[len("../../bin/") :] if path.startswith("../../bin/") else path
            )
            if canonical in claimed or canonical not in files:
                raise ReleaseValidationError("Windows pip RECORD ownership differs")
            claimed.add(canonical)
            owned.add(canonical)
            raw = files[canonical]
            if path == record:
                if digest or size:
                    raise ReleaseValidationError("Windows pip RECORD authenticates itself")
            elif digest != _digest(raw) or size != str(len(raw)):
                raise ReleaseValidationError("Windows pip RECORD payload is not current")
            if path.startswith("../../bin/"):
                if (
                    canonical.count("/") != 1
                    or not canonical.lower().endswith(".exe")
                    or not raw.startswith(b"MZ")
                ):
                    raise ReleaseValidationError("Windows pip produced an unexpected launcher")
                continue
            if path != record:
                expected = payloads.get(path)
                if expected is None:
                    expected = {
                        f"{dist_info}/INSTALLER": b"pip\n",
                        f"{dist_info}/REQUESTED": b"",
                    }.get(path)
                if expected is None or raw != expected:
                    raise ReleaseValidationError(
                        "Windows pip payload differs from its locked wheel"
                    )
                retained[path] = raw
            keep.append((path, digest, size))
        if not owned >= {*payloads, record}:
            raise ReleaseValidationError("Windows pip omitted a locked payload")
        stream = io.StringIO(newline="")
        csv.writer(stream, lineterminator="\n").writerows(keep)
        retained[record] = stream.getvalue().encode()
    if claimed != set(files):
        raise ReleaseValidationError("Windows pip produced unclaimed files")
    tree_paths(retained)
    return retained
