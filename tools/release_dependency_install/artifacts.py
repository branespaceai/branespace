"""Exact external Core artifact custody for offline server installation."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_support.archives import (
    release_source_payloads_from_git,
    validate_checksums,
    validate_sdist,
    validate_wheel,
)
from tools.release_support.identity import CORE_VERSION, ReleaseArtifacts


@dataclass(frozen=True, slots=True)
class CoreArtifactSnapshot:
    """One exact wheel/sdist/checksum snapshot bound to R and L."""

    root: Path
    root_identity: tuple[int, ...]
    wheel: Path
    wheel_bytes: bytes
    entries: tuple[tuple[str, bytes, tuple[int, ...]], ...]


def inspect_core_artifacts(
    artifact_directory: Path,
    *,
    runtime_pin: str,
    compatibility_lock: Mapping[str, object] | None,
) -> CoreArtifactSnapshot:
    """Validate and capture the exact qualified Core artifact directory."""

    root = _canonical_private_directory(artifact_directory)
    artifacts = ReleaseArtifacts(
        directory=root,
        wheel=root / f"branespace-{CORE_VERSION}-py3-none-any.whl",
        sdist=root / f"branespace-{CORE_VERSION}.tar.gz",
        checksums=root / "SHA256SUMS",
    )
    before_root = _identity(root.lstat())
    try:
        names = {path.name for path in root.iterdir()}
    except OSError as exc:
        raise ReleaseValidationError("Core artifact directory is unavailable") from exc
    if names != {artifacts.wheel.name, artifacts.sdist.name, artifacts.checksums.name}:
        raise ReleaseValidationError("Core artifact directory inventory is invalid")
    source_payloads = release_source_payloads_from_git(runtime_pin)
    validate_wheel(artifacts.wheel, source_payloads=source_payloads)
    validate_sdist(artifacts.sdist, source_payloads=source_payloads)
    validate_checksums(artifacts)
    archives = (("core_wheel", artifacts.wheel), ("core_sdist", artifacts.sdist))
    captured = tuple(
        _capture_file(path, label=role)
        for role, path in (*archives, ("checksums", artifacts.checksums))
    )
    by_role = {role: contents for role, contents, _identity_value in captured}
    digests = {
        role: (path.name, hashlib.sha256(by_role[role]).hexdigest()) for role, path in archives
    }
    expected_checksums = "".join(f"{digest}  {name}\n" for name, digest in digests.values())
    if by_role["checksums"] != expected_checksums.encode("ascii"):
        raise ReleaseValidationError("Core artifact checksum snapshot is invalid")
    if compatibility_lock is not None:
        records = _mapping(
            compatibility_lock.get("artifacts"), label="compatibility lock artifacts"
        )
        for role, (name, digest) in digests.items():
            record = _mapping(records.get(role), label=f"compatibility lock {role}")
            if record != {"bundle_path": f"artifacts/{name}", "sha256": f"sha256:{digest}"}:
                raise ReleaseValidationError("Core artifacts do not match the compatibility lock")
    after_root = _identity(root.lstat())
    if before_root != after_root:
        raise ReleaseValidationError("Core artifact directory changed during inspection")
    return CoreArtifactSnapshot(
        root=root,
        root_identity=after_root,
        wheel=artifacts.wheel,
        wheel_bytes=by_role["core_wheel"],
        entries=captured,
    )


def validate_core_artifacts_current(
    snapshot: CoreArtifactSnapshot,
    *,
    runtime_pin: str,
    compatibility_lock: Mapping[str, object] | None,
) -> None:
    """Re-inspect A and require exact identity and byte equality."""

    current = inspect_core_artifacts(
        snapshot.root,
        runtime_pin=runtime_pin,
        compatibility_lock=compatibility_lock,
    )
    if current != snapshot:
        raise ReleaseValidationError("Core artifacts changed during installation")


def _canonical_private_directory(path: Path) -> Path:
    if not isinstance(path, Path) or not path.is_absolute() or path.is_symlink():
        raise ReleaseValidationError("Core artifact directory path is invalid")
    try:
        root = path.resolve(strict=True)
        status = root.lstat()
    except OSError as exc:
        raise ReleaseValidationError("Core artifact directory is unavailable") from exc
    if (
        root != path
        or not stat.S_ISDIR(status.st_mode)
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) != 0o700
    ):
        raise ReleaseValidationError("Core artifact directory is not canonical and private")
    return root


def _capture_file(path: Path, *, label: str) -> tuple[str, bytes, tuple[int, ...]]:
    try:
        before = path.lstat()
    except OSError as exc:
        raise ReleaseValidationError(f"{label} artifact is unavailable") from exc
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_uid != os.geteuid()
        or stat.S_IMODE(before.st_mode) != 0o600
        or before.st_nlink != 1
    ):
        raise ReleaseValidationError(f"{label} artifact identity is unsafe")
    contents = read_regular_input(path, label=label)
    try:
        after = path.lstat()
    except OSError as exc:
        raise ReleaseValidationError(f"{label} artifact changed while read") from exc
    if _identity(before) != _identity(after):
        raise ReleaseValidationError(f"{label} artifact changed while read")
    return label, contents, _identity(after)


def _mapping(value: object, *, label: str) -> Mapping[str, object]:
    if type(value) is not dict:
        raise ReleaseValidationError(f"{label} is invalid")
    return value


def _identity(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
    )


__all__ = (
    "CoreArtifactSnapshot",
    "inspect_core_artifacts",
    "validate_core_artifacts_current",
)
