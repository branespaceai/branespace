"""Fresh exact-R rebuild comparison against an already-final compatibility lock."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from tools.compatibility.compatibility_lock import canonical_json_bytes
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.publication import publish_directory_no_replace
from tools.release_support.archives import (
    release_source_payloads_from_git,
    sha256_file,
    validate_checksums,
    validate_sdist,
    validate_wheel,
)
from tools.release_support.build import _qualified_output_directory, build_release_artifacts
from tools.release_support.compatibility import _load_lock
from tools.release_support.identity import BuildProfile, ReleaseArtifacts, ReleaseValidationError
from tools.release_support.inputs import validate_release_inputs


def verify_rebuild_artifacts(
    output_directory: Path,
    *,
    compatibility_lock: Path,
    runtime_pin: str,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
    dependency_wheelhouse: Path,
) -> ReleaseArtifacts:
    """Rebuild R and publish only if both archive bytes equal final L."""

    output = _qualified_output_directory(output_directory)
    if output.exists() or output.is_symlink():
        raise ReleaseValidationError(f"release output already exists: {output}")
    try:
        parent = output.parent.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError("rebuild output parent is unavailable") from exc
    candidate = Path(tempfile.mkdtemp(prefix=f".{output.name}.rebuild-", dir=parent))
    candidate.rmdir()
    try:
        lock_bytes = read_regular_input(compatibility_lock, label="compatibility lock")
        lock = _load_lock(compatibility_lock, build_profile=build_profile)
        if lock_bytes != canonical_json_bytes(lock):
            raise ReleaseValidationError("compatibility lock changed while it was read")
        _require_runtime_pin(lock, runtime_pin)
        artifacts = build_release_artifacts(
            candidate,
            runtime_pin=runtime_pin,
            build_profile=build_profile,
            dependency_wheelhouse=dependency_wheelhouse,
        )
        records = _mapping(lock["artifacts"], label="artifacts")
        for role, artifact in (
            ("core_wheel", artifacts.wheel),
            ("core_sdist", artifacts.sdist),
        ):
            record = _mapping(records[role], label=f"artifacts.{role}")
            bundle_path = record["bundle_path"]
            if type(bundle_path) is not str or PurePosixPath(bundle_path).name != artifact.name:
                raise ReleaseValidationError(f"{role} filename differs from the final lock")
            found = f"sha256:{sha256_file(artifact)}"
            if record["sha256"] != found:
                raise ReleaseValidationError(f"{role} rebuild digest differs from the final lock")
        validate_release_inputs(runtime_pin=runtime_pin, build_profile=build_profile)
        if read_regular_input(compatibility_lock, label="compatibility lock") != lock_bytes:
            raise ReleaseValidationError("compatibility lock changed during exact rebuild")
        publish_directory_no_replace(candidate, output)
    except BaseException:
        shutil.rmtree(candidate, ignore_errors=True)
        raise
    published = ReleaseArtifacts(
        directory=output,
        wheel=output / artifacts.wheel.name,
        sdist=output / artifacts.sdist.name,
        checksums=output / artifacts.checksums.name,
    )
    try:
        payloads = release_source_payloads_from_git(runtime_pin)
        validate_wheel(published.wheel, source_payloads=payloads)
        validate_sdist(published.sdist, source_payloads=payloads)
        validate_checksums(published)
        if read_regular_input(compatibility_lock, label="compatibility lock") != lock_bytes:
            raise ReleaseValidationError("compatibility lock changed after exact rebuild")
        validate_release_inputs(runtime_pin=runtime_pin, build_profile=build_profile)
    except ReleaseValidationError as exc:
        raise ReleaseValidationError(
            "lock-matching artifacts were published, but final qualification failed; "
            "preserve the output and treat it as unqualified"
        ) from exc
    return published


def _require_runtime_pin(lock: Mapping[str, object], runtime_pin: str) -> None:
    pins = _mapping(lock["source_pins"], label="source_pins")
    core = _mapping(pins["core"], label="source_pins.core")
    if core["commit"] != runtime_pin:
        raise ReleaseValidationError("compatibility lock Core pin differs from runtime R")


def _mapping(value: object, *, label: str) -> Mapping[str, object]:
    if type(value) is not dict:
        raise ReleaseValidationError(f"{label} must be an object")
    return value
