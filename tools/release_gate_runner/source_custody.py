"""Direct-gate source coordinates and distinct input-root custody."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.source_coordinates import MONOREPO_ID, SourcePin
from tools.release_gate_runner.coordinates import (
    LOCK_ROLE_BY_WORKING_ROLE,
    RolePaths,
    require_repository_pin,
)


def locked_role_source(lock: Mapping[str, object], working_role: str) -> SourcePin:
    source_pins = lock.get("source_pins")
    lock_role = LOCK_ROLE_BY_WORKING_ROLE.get(working_role)
    if not isinstance(source_pins, Mapping) or lock_role is None:
        raise ReleaseValidationError("direct gate working role has no locked source pin")
    coordinate = source_pins.get(lock_role)
    if not isinstance(coordinate, Mapping):
        raise ReleaseValidationError("direct gate working role source pin is invalid")
    return SourcePin.parse(lock_role, coordinate)


def tier_fixture_repository_id(lock: Mapping[str, object]) -> str:
    """The test fixtures share one complete, locked Plugins checkout."""
    projects = (
        locked_role_source(lock, role)
        for role in LOCK_ROLE_BY_WORKING_ROLE
        if role != "core_runtime"
    )
    revisions = {(project.repository_id, project.commit) for project in projects}
    if len(revisions) != 1 or next(iter(revisions))[0] != MONOREPO_ID:
        raise ReleaseValidationError("Core test tiers require one locked official plugin monorepo")
    return MONOREPO_ID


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
    lock: Mapping[str, object],
    evidence_directory: Path,
    diagnostic_directory: Path,
    dependency_wheelhouse: Path,
    python_environment: Path,
    compatibility_lock: Path,
    artifact_directory: Path | None,
    verified_rebuild_directory: Path | None,
    additional_roots: Sequence[Path] = (),
) -> None:
    roots = [
        evidence_directory,
        diagnostic_directory,
        dependency_wheelhouse,
        python_environment,
    ]
    roots.extend(path for path in (artifact_directory, verified_rebuild_directory) if path)
    roots.extend(additional_roots)
    if any(compatibility_lock == root or root in compatibility_lock.parents for root in roots):
        raise ReleaseValidationError("direct gate compatibility lock must be outside gate roots")
    repositories = tuple(
        dict.fromkeys(
            locked_role_source(lock, role).repository_root(roles.for_working_role(role))
            for role in LOCK_ROLE_BY_WORKING_ROLE
        )
    )
    if any(
        compatibility_lock == repository or repository in compatibility_lock.parents
        for repository in repositories
    ):
        raise ReleaseValidationError("direct gate compatibility lock must be outside source trees")
    all_roots = (*repositories, *roots)
    for index, left in enumerate(all_roots):
        for right in all_roots[index + 1 :]:
            if left == right or left in right.parents or right in left.parents:
                raise ReleaseValidationError("direct gate inputs and outputs must not overlap")


__all__ = (
    "locked_role_source",
    "require_distinct_input_roots",
    "require_execution_repositories_current",
    "require_optional_placeholder_exact",
    "tier_fixture_repository_id",
)
