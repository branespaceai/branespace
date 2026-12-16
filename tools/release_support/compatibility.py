"""Qualified compatibility-lock and complete release-bundle gates."""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

from tools.compatibility.compatibility_lock import (
    ACCEPTANCE_AUDIT_SOURCE_PATH,
    COMPATIBILITY_LOCK_SOURCE_PATH,
    LOCK_FILENAME,
    CompatibilityLockError,
    canonical_json_bytes,
    load_compatibility_lock,
    validate_acceptance_audit_bytes,
    verify_bundle,
)
from tools.four_role_acceptance_support.acceptance_lock import load_four_role_lock
from tools.four_role_acceptance_support.base import FourRoleAcceptanceError
from tools.release_support.bundle import (
    BundleRepository,
    read_pinned_file,
    validate_closeout_derivation,
    verify_qualified_release_bundle,
)
from tools.release_support.identity import BuildProfile, ReleaseValidationError
from tools.release_support.inputs import validate_release_inputs


def validate_release_compatibility_lock(
    path: Path,
    *,
    runtime_pin: str,
    closeout: BundleRepository,
) -> None:
    """Validate one lock against clean runtime R and exact closeout K."""
    validate_release_inputs(runtime_pin=runtime_pin)
    validate_closeout_derivation(closeout, runtime_pin=runtime_pin)
    lock = _load_lock(path)
    _require_core_runtime_pin(lock, runtime_pin=runtime_pin)
    expected = read_pinned_file(
        closeout,
        PurePosixPath(COMPATIBILITY_LOCK_SOURCE_PATH),
    )
    if canonical_json_bytes(lock) != expected:
        raise ReleaseValidationError("compatibility lock is not the exact closeout Git blob")
    audit_bytes = read_pinned_file(closeout, PurePosixPath(ACCEPTANCE_AUDIT_SOURCE_PATH))
    try:
        validate_acceptance_audit_bytes(audit_bytes, lock=lock)
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"closeout acceptance audit is invalid: {exc}") from exc
    validate_closeout_derivation(closeout, runtime_pin=runtime_pin)
    validate_release_inputs(runtime_pin=runtime_pin)


def verify_release_bundle(
    root: Path,
    *,
    runtime_pin: str,
    closeout: BundleRepository,
    ollama_provider_repository: Path,
    openai_provider_repository: Path,
    public_text_link_filter_repository: Path,
    agentic_engine_repository: Path,
    memory_repository: Path,
    macos_computer_repository: Path,
    spatial_local_lexical_repository: Path,
) -> None:
    """Prove one bundle against clean R/K and every exact source object."""
    validate_release_inputs(runtime_pin=runtime_pin)
    lock = verify_qualified_release_bundle(
        root,
        runtime_pin=runtime_pin,
        closeout=closeout,
        ollama_provider_root=ollama_provider_repository,
        openai_provider_root=openai_provider_repository,
        public_text_link_filter_root=public_text_link_filter_repository,
        agentic_engine_root=agentic_engine_repository,
        memory_root=memory_repository,
        macos_computer_root=macos_computer_repository,
        spatial_local_lexical_root=spatial_local_lexical_repository,
    )
    _require_four_role_coordinates(root / LOCK_FILENAME, lock)
    _require_core_runtime_pin(lock, runtime_pin=runtime_pin)
    validate_release_inputs(runtime_pin=runtime_pin)
    try:
        final_lock = verify_bundle(root)
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"release bundle changed during qualification: {exc}") from exc
    if canonical_json_bytes(final_lock) != canonical_json_bytes(lock):
        raise ReleaseValidationError("release bundle lock changed during qualification")


def _load_lock(
    path: Path, *, build_profile: BuildProfile = BuildProfile.ORIGINAL
) -> dict[str, object]:
    try:
        lock = load_compatibility_lock(path)
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"compatibility lock is invalid: {exc}") from exc
    _require_four_role_coordinates(path, lock, build_profile=build_profile)
    return lock


def _require_four_role_coordinates(
    path: Path, lock: dict[str, object], *, build_profile: BuildProfile = BuildProfile.ORIGINAL
) -> None:
    try:
        four_role = load_four_role_lock(path, build_profile=build_profile)
    except FourRoleAcceptanceError as exc:
        raise ReleaseValidationError(
            "compatibility lock is not the exact four-role profile"
        ) from exc
    expected = f"sha256:{hashlib.sha256(canonical_json_bytes(lock)).hexdigest()}"
    if four_role.sha256 != expected:
        raise ReleaseValidationError("compatibility lock changed during four-role validation")


def _require_core_runtime_pin(lock: dict[str, object], *, runtime_pin: str) -> None:
    source_pins = lock.get("source_pins")
    core = source_pins.get("core") if type(source_pins) is dict else None
    found = core.get("commit") if type(core) is dict else None
    if found != runtime_pin:
        raise ReleaseValidationError(
            "compatibility lock Core pin does not match the qualified runtime pin: "
            f"expected {runtime_pin}, found {found!r}"
        )
