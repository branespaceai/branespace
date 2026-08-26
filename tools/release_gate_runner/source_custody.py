"""Direct-gate source coordinates and distinct input-root custody."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_gate_runner.coordinates import RolePaths, require_repository_pin
from tools.release_support.identity import GIT_COMMIT_PATTERN


def locked_role_commit(lock: Mapping[str, object], working_role: str) -> str:
    source_pins = lock.get("source_pins")
    role_names = {
        "core_runtime": "core",
        "ollama_provider": "ollama_provider",
        "openai_provider": "openai_provider",
        "public_text_link_filter": "public_text_link_filter",
        "spatial_local_lexical": "spatial_local_lexical",
        "agentic_engine": "agentic_engine",
        "memory": "memory",
        "macos_computer": "macos_computer_resource",
    }
    lock_role = role_names.get(working_role)
    if not isinstance(source_pins, Mapping) or lock_role is None:
        raise ReleaseValidationError("direct gate working role has no locked source pin")
    coordinate = source_pins.get(lock_role)
    commit = coordinate.get("commit") if isinstance(coordinate, Mapping) else None
    if type(commit) is not str or GIT_COMMIT_PATTERN.fullmatch(commit) is None:
        raise ReleaseValidationError("direct gate working role source pin is invalid")
    return commit


def require_execution_repositories_current(
    repositories: Sequence[tuple[Path, str]],
    *,
    environment: Mapping[str, str],
) -> None:
    for repository, expected_pin in repositories:
        require_repository_pin(
            repository,
            expected=expected_pin,
            environment=environment,
        )


def require_optional_placeholder_exact(
    command_template: str,
    *,
    name: str,
    value: Path | None,
    implicitly_required: bool = False,
) -> None:
    referenced = f"{{{name}}}" in command_template or implicitly_required
    if referenced != (value is not None):
        raise ReleaseValidationError("direct gate optional placeholder input is not exact")


def require_distinct_input_roots(
    *,
    roles: RolePaths,
    evidence_directory: Path,
    diagnostic_directory: Path,
    dependency_wheelhouse: Path,
    python_environment: Path,
    compatibility_lock: Path,
    artifact_directory: Path | None,
    verified_rebuild_directory: Path | None,
    additional_roots: Sequence[Path] = (),
) -> None:
    repositories = (
        roles.core_runtime,
        roles.ollama_provider,
        roles.openai_provider,
        roles.public_text_link_filter,
        roles.spatial_local_lexical,
        roles.agentic_engine,
        roles.memory,
        roles.macos_computer,
    )
    roots = [
        evidence_directory,
        diagnostic_directory,
        dependency_wheelhouse,
        python_environment,
    ]
    roots.extend(path for path in (artifact_directory, verified_rebuild_directory) if path)
    roots.extend(additional_roots)
    if any(
        compatibility_lock == repository or repository in compatibility_lock.parents
        for repository in repositories
    ):
        raise ReleaseValidationError("direct gate compatibility lock must be outside source trees")
    if any(compatibility_lock == root or root in compatibility_lock.parents for root in roots):
        raise ReleaseValidationError("direct gate compatibility lock must be outside gate roots")
    all_roots = (*repositories, *roots)
    for index, left in enumerate(all_roots):
        for right in all_roots[index + 1 :]:
            if left == right or left in right.parents or right in left.parents:
                raise ReleaseValidationError("direct gate inputs and outputs must not overlap")


__all__ = (
    "locked_role_commit",
    "require_distinct_input_roots",
    "require_execution_repositories_current",
    "require_optional_placeholder_exact",
)
