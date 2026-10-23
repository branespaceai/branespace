"""Exact clean-source verification for the final release acceptance gate."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path

from tools.compatibility.compatibility_lock import (
    CompatibilityLockError,
    canonical_json_bytes,
    load_compatibility_lock,
)
from tools.four_role_acceptance_support.acceptance_lock import load_four_role_lock
from tools.four_role_acceptance_support.base import FourRoleAcceptanceError
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_foundation.source_coordinates import SourcePin
from tools.release_support.identity import REPOSITORY_ROOT, ReleaseValidationError
from tools.release_support.inputs import validate_release_inputs


def verify_clean_source_pins(
    *,
    runtime_pin: str,
    compatibility_lock: Path,
    ollama_provider_repository: Path,
    openai_provider_repository: Path,
    public_text_link_filter_repository: Path,
    spatial_local_lexical_repository: Path,
    agentic_engine_repository: Path,
    memory_repository: Path,
    macos_computer_repository: Path,
) -> None:
    """Require Core and every plugin source at exact clean locked commits."""

    lock_bytes = read_regular_input(compatibility_lock, label="compatibility lock")
    lock = _load_exact_lock(compatibility_lock)
    if lock_bytes != canonical_json_bytes(lock):
        raise ReleaseValidationError("compatibility lock changed while it was read")
    source_pins = _mapping(lock["source_pins"], label="source_pins")
    repositories = (
        ("Core runtime", REPOSITORY_ROOT, runtime_pin, "core"),
        ("Ollama provider", ollama_provider_repository, None, "ollama_provider"),
        ("OpenAI provider", openai_provider_repository, None, "openai_provider"),
        (
            "public-text link filter",
            public_text_link_filter_repository,
            None,
            "public_text_link_filter",
        ),
        (
            "spatial local-lexical provider",
            spatial_local_lexical_repository,
            None,
            "spatial_local_lexical",
        ),
        ("Agentic Engine", agentic_engine_repository, None, "agentic_engine"),
        ("Memory", memory_repository, None, "memory"),
        (
            "macOS computer resource",
            macos_computer_repository,
            None,
            "macos_computer_resource",
        ),
    )
    core = _mapping(source_pins["core"], label="source_pins.core")
    if core["commit"] != runtime_pin:
        raise ReleaseValidationError("compatibility lock Core pin differs from runtime R")
    validate_release_inputs(runtime_pin=runtime_pin)
    verified = set()
    for label, repository, explicit_commit, role in repositories:
        coordinate = _mapping(source_pins[role], label=f"source_pins.{role}")
        expected = explicit_commit or str(coordinate["commit"])
        pin = SourcePin.parse(role, coordinate)
        root = pin.repository_root(repository)
        if (root, expected) not in verified:
            _validate_exact_clean_repository(root, expected=expected, label=label)
            verified.add((root, expected))
    final_bytes = read_regular_input(compatibility_lock, label="compatibility lock")
    if final_bytes != lock_bytes:
        raise ReleaseValidationError("compatibility lock changed during clean-pin verification")


def _load_exact_lock(path: Path) -> dict[str, object]:
    try:
        lock = load_compatibility_lock(path)
        four_role = load_four_role_lock(path)
    except (CompatibilityLockError, FourRoleAcceptanceError) as exc:
        raise ReleaseValidationError("compatibility lock is not the exact release profile") from exc
    if four_role.sha256 != _sha256_canonical(lock):
        raise ReleaseValidationError("compatibility lock validators disagree")
    return lock


def _validate_exact_clean_repository(repository: Path, *, expected: str, label: str) -> None:
    verify_exact_pinned_worktree(repository, expected, label)


def _mapping(value: object, *, label: str) -> Mapping[str, object]:
    if type(value) is not dict:
        raise ReleaseValidationError(f"{label} must be an object")
    return value


def _sha256_canonical(lock: Mapping[str, object]) -> str:
    return f"sha256:{hashlib.sha256(canonical_json_bytes(lock)).hexdigest()}"
