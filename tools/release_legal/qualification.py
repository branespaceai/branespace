"""Bind legal evidence inputs to one already-qualified compatibility lock."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from tools.compatibility.compatibility_lock import validate_compatibility_lock_bytes
from tools.compatibility.compatibility_primitives import CompatibilityLockError
from tools.release_legal.model import (
    CapturedFile,
    CoreArtifact,
    QualifiedRelease,
    ReleaseLegalError,
)

_DIGEST = re.compile(r"sha256:([0-9a-f]{64})")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_EXPECTED_LOCK_PATHS = {
    "server_macos_arm64_py314": "locks/pylock.server-macos-arm64-py314.toml",
    "dev_macos_arm64_py314": "locks/pylock.dev-macos-arm64-py314.toml",
}


def bind_qualified_release(
    compatibility_lock: CapturedFile,
    *,
    server_lock: CapturedFile,
    dev_lock: CapturedFile,
    core_wheel: CoreArtifact,
    core_sdist: CoreArtifact,
) -> QualifiedRelease:
    """Require all mutable inputs to match exact coordinates in the qualified lock."""

    try:
        value = validate_compatibility_lock_bytes(compatibility_lock.contents)
    except CompatibilityLockError as exc:
        raise ReleaseLegalError("qualified compatibility lock is invalid") from exc
    if type(value) is not dict:
        raise ReleaseLegalError("qualified compatibility lock root is invalid")
    release = _mapping(value.get("release"), label="release")
    if release.get("product") != "branespace" or release.get("version") != core_wheel.version:
        raise ReleaseLegalError("Core artifacts do not match the qualified release identity")
    if core_sdist.version != core_wheel.version:
        raise ReleaseLegalError("Core artifact versions disagree")

    dependency_locks = _mapping(value.get("dependency_locks"), label="dependency locks")
    _bind_record(
        dependency_locks,
        "server_macos_arm64_py314",
        digest=server_lock.sha256,
        filename=None,
    )
    _bind_record(
        dependency_locks,
        "dev_macos_arm64_py314",
        digest=dev_lock.sha256,
        filename=None,
    )
    artifacts = _mapping(value.get("artifacts"), label="artifacts")
    _bind_record(
        artifacts,
        "core_wheel",
        digest=core_wheel.sha256,
        filename=core_wheel.filename,
    )
    _bind_record(
        artifacts,
        "core_sdist",
        digest=core_sdist.sha256,
        filename=core_sdist.filename,
    )

    source_pins = _mapping(value.get("source_pins"), label="source pins")
    core_pin = _mapping(source_pins.get("core"), label="Core source pin")
    commit = core_pin.get("commit")
    if core_pin.get("repository_id") != "branespace" or not isinstance(commit, str):
        raise ReleaseLegalError("qualified Core source pin is invalid")
    if _COMMIT.fullmatch(commit) is None:
        raise ReleaseLegalError("qualified Core source commit is invalid")
    return QualifiedRelease(
        compatibility_lock_sha256=compatibility_lock.sha256,
        core_source_commit=commit,
    )


def _bind_record(
    records: dict[str, object],
    role: str,
    *,
    digest: str,
    filename: str | None,
) -> None:
    record = _mapping(records.get(role), label=f"{role} record")
    if set(record) != {"bundle_path", "sha256"}:
        raise ReleaseLegalError(f"qualified {role} record is invalid")
    bundle_path = record["bundle_path"]
    locked_digest = record["sha256"]
    match = _DIGEST.fullmatch(locked_digest) if isinstance(locked_digest, str) else None
    if (
        not isinstance(bundle_path, str)
        or PurePosixPath(bundle_path).is_absolute()
        or "\\" in bundle_path
        or any(part in {"", ".", ".."} for part in PurePosixPath(bundle_path).parts)
        or match is None
        or match.group(1) != digest
    ):
        raise ReleaseLegalError(f"{role} differs from the qualified compatibility lock")
    expected_path = _EXPECTED_LOCK_PATHS.get(role)
    if expected_path is not None and bundle_path != expected_path:
        raise ReleaseLegalError(f"qualified {role} bundle path is invalid")
    if filename is not None and PurePosixPath(bundle_path).name != filename:
        raise ReleaseLegalError(f"qualified {role} filename is invalid")


def _mapping(value: object, *, label: str) -> dict[str, object]:
    if type(value) is not dict:
        raise ReleaseLegalError(f"qualified compatibility lock {label} is invalid")
    return value


__all__ = ("bind_qualified_release",)
