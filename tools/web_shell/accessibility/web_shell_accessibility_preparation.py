#!/usr/bin/env python3
"""Qualify release inputs and prepare independent accessibility review."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from branespace.app.runtime.web_shell_installed_core import (  # noqa: E402
    CapturedReleaseFile,
    WebShellReleaseError,
    capture_release_file,
    require_distinct_roles,
)
from tools.compatibility.compatibility_lock import load_compatibility_lock  # noqa: E402
from tools.release_dependency_install.artifacts import (  # noqa: E402
    inspect_core_artifacts,
    validate_core_artifacts_current,
)
from tools.release_foundation.errors import ReleaseValidationError  # noqa: E402
from tools.release_foundation.repository import verify_exact_pinned_worktree  # noqa: E402
from tools.release_support.identity import (  # noqa: E402
    QUALIFIED_MACHINE,
    QUALIFIED_MACOS_BUILD,
    QUALIFIED_MACOS_VERSION,
)
from tools.release_support.inputs import validate_qualified_host  # noqa: E402
from tools.web_shell.acceptance.web_shell_acceptance_contract import (  # noqa: E402
    WebShellAcceptanceError,
    source_pins_from_lock,
)
from tools.web_shell.acceptance.web_shell_acceptance_diagnostics import (  # noqa: E402
    WebShellDiagnosticSession,
)
from tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs import (  # noqa: E402
    COORDINATES_FILENAME,
    ORDINARY_EVIDENCE_FILENAME,
    REDUCED_EVIDENCE_FILENAME,
    AccessibilityPreparationIdentity,
    MotionConfirmation,
    ProbeRunner,
    _require_empty_private_output_directory,
    _require_published_review_identity,
    prepare_accessibility_review_inputs,
)
from tools.web_shell.distribution.web_shell_compatibility import (  # noqa: E402
    WebShellCompatibilityError,
    validate_web_shell_compatibility_record_bytes,
)
from tools.web_shell.distribution.web_shell_release_target import (  # noqa: E402
    EXPECTED_SAFARI_BUILD,
    EXPECTED_SAFARI_BUNDLE_ID,
    EXPECTED_SAFARI_VERSION,
)
from tools.web_shell.legal.web_shell_legal import _ProjectLegalPolicy  # noqa: E402
from tools.web_shell_acceptance_phases.artifact_workspace import (  # noqa: E402
    web_shell_artifact_workspace,
)
from tools.web_shell_acceptance_phases.contracts import (  # noqa: E402
    AcceptanceContext,
    WebShellAcceptanceSpec,
)
from tools.web_shell_browser_support.web_shell_browser import (  # noqa: E402
    SafariRuntimeCoordinates,
    WebShellBrowserError,
    capture_safari_runtime_coordinates,
)

if TYPE_CHECKING:
    from tools.web_shell_acceptance_phases.artifact_workspace import (
        WebShellArtifactQualificationWorkspace,
    )


@dataclass(frozen=True, slots=True)
class AccessibilityReviewPreparationSpec:
    runtime_pin: str
    compatibility_lock: Path
    core_wheel: Path
    core_artifact_directory: Path
    dependency_wheelhouse: Path
    shell_archive: Path
    shell_compatibility: Path
    expected_shell_compatibility_sha256: str
    node_executable: Path
    npm_cli: Path
    npm_cache: Path
    integration_contract: Path
    review_directory: Path
    repositories: Mapping[str, Path] = field(repr=False)


def prepare_accessibility_review(
    spec: AccessibilityReviewPreparationSpec,
    *,
    _source_repository: Path = REPOSITORY_ROOT,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
    _safari_coordinates: SafariRuntimeCoordinates | None = None,
    _validate_host: bool = True,
    _confirm_motion_setting: MotionConfirmation | None = None,
    _probe_runner: ProbeRunner | None = None,
) -> AccessibilityPreparationIdentity:
    """Qualify exact release inputs and perform the two pre-review probe runs."""

    if type(spec) is not AccessibilityReviewPreparationSpec:
        raise WebShellAcceptanceError("Web Shell accessibility review specification is invalid")
    if _validate_host:
        validate_qualified_host()
    _require_empty_private_output_directory(spec.review_directory)
    lock = _load_lock(spec.compatibility_lock)
    source_pins = source_pins_from_lock(lock)
    _require_runtime_pin(source_pins, spec.runtime_pin)
    _require_repositories(spec.repositories, source_pins)
    verify_exact_pinned_worktree(
        _source_repository,
        spec.runtime_pin,
        "Web Shell accessibility review source",
    )
    artifact_snapshot = inspect_core_artifacts(
        spec.core_artifact_directory,
        runtime_pin=spec.runtime_pin,
        compatibility_lock=lock,
    )
    _canonical_directory(spec.dependency_wheelhouse, label="dependency wheelhouse")
    _canonical_directory(spec.npm_cache, label="npm cache")
    captures = _capture_release_inputs(spec)
    if captures["core_wheel"].contents != artifact_snapshot.wheel_bytes:
        raise WebShellAcceptanceError("Web Shell accessibility Core wheel changed")
    expected_compatibility = _require_digest(
        spec.expected_shell_compatibility_sha256,
        label="expected Shell compatibility digest",
    )
    if captures["compatibility_record"].sha256 != expected_compatibility:
        raise WebShellAcceptanceError("Shell compatibility record digest differs")
    safari = _capture_qualified_safari(_safari_coordinates)
    _require_locked_host(lock)
    with tempfile.TemporaryDirectory(prefix="branespace-accessibility-preparation-") as raw:
        temporary = Path(raw).resolve()
        os.chmod(temporary, 0o700)
        diagnostics = WebShellDiagnosticSession.open_new(temporary / "diagnostics")
        acceptance_spec = _acceptance_spec(spec, diagnostic_directory=diagnostics.root)
        context = AcceptanceContext(
            spec=acceptance_spec,
            lock=lock,
            captures=captures,
            artifact_snapshot=artifact_snapshot,
            source_pins=source_pins,
            safari=safari,
            diagnostics=diagnostics,
        )
        try:
            with web_shell_artifact_workspace(
                context,
                _project_legal_policy=_project_legal_policy,
                _repository_root=_source_repository,
            ) as artifact_workspace:
                artifact_workspace.qualify()
                qualified = replace(context, artifact_workspace=artifact_workspace)
                _validate_compatibility(
                    qualified,
                    artifact_workspace=artifact_workspace,
                    _project_legal_policy=_project_legal_policy,
                )
                # Imported lazily so the secret-delivery membrane remains
                # independently testable from acceptance phase composition.
                from tools.web_shell.acceptance.web_shell_acceptance import _installed_core_context

                with _installed_core_context(qualified) as installed:
                    identity = prepare_accessibility_review_inputs(
                        installed,
                        spec.review_directory,
                        _confirm_motion_setting=_confirm_motion_setting,
                        _probe_runner=_probe_runner,
                    )
                artifact_workspace.validate_selected_artifact(captures["shell_archive"].contents)
        finally:
            diagnostics.close()
    validate_core_artifacts_current(
        artifact_snapshot,
        runtime_pin=spec.runtime_pin,
        compatibility_lock=lock,
    )
    _require_repositories(spec.repositories, source_pins)
    if _capture_release_inputs(spec) != captures:
        raise WebShellAcceptanceError("Web Shell accessibility release inputs changed")
    if _capture_qualified_safari(_safari_coordinates) != safari:
        raise WebShellAcceptanceError("Safari runtime changed during accessibility preparation")
    verify_exact_pinned_worktree(
        _source_repository,
        spec.runtime_pin,
        "Web Shell accessibility review source",
    )
    _require_published_review_identity(spec.review_directory, identity)
    return identity


def _capture_release_inputs(
    spec: AccessibilityReviewPreparationSpec,
) -> dict[str, CapturedReleaseFile]:
    inputs = {
        "compatibility_lock": spec.compatibility_lock,
        "core_wheel": spec.core_wheel,
        "shell_archive": spec.shell_archive,
        "compatibility_record": spec.shell_compatibility,
        "node_executable": spec.node_executable,
        "npm_cli": spec.npm_cli,
        "integration_contract": spec.integration_contract,
    }
    try:
        captures = {
            role: capture_release_file(_canonical_file(path, label=role), role=role)
            for role, path in inputs.items()
        }
        require_distinct_roles(captures)
    except WebShellReleaseError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility release inputs are invalid") from exc
    return captures


def _acceptance_spec(
    spec: AccessibilityReviewPreparationSpec,
    *,
    diagnostic_directory: Path,
) -> WebShellAcceptanceSpec:
    unavailable = spec.review_directory / ".not-an-acceptance-input"
    return WebShellAcceptanceSpec(
        runtime_pin=spec.runtime_pin,
        compatibility_lock=spec.compatibility_lock,
        core_wheel=spec.core_wheel,
        core_artifact_directory=spec.core_artifact_directory,
        dependency_wheelhouse=spec.dependency_wheelhouse,
        shell_archive=spec.shell_archive,
        shell_compatibility=spec.shell_compatibility,
        expected_shell_compatibility_sha256=spec.expected_shell_compatibility_sha256,
        node_executable=spec.node_executable,
        npm_cli=spec.npm_cli,
        npm_cache=spec.npm_cache,
        integration_contract=spec.integration_contract,
        accessibility_review=unavailable,
        accessibility_review_signature=unavailable,
        rollback_record=unavailable,
        diagnostic_directory=diagnostic_directory,
        repositories=spec.repositories,
        result=unavailable,
    )


def _validate_compatibility(
    context: AcceptanceContext,
    *,
    artifact_workspace: WebShellArtifactQualificationWorkspace,
    _project_legal_policy: _ProjectLegalPolicy | None,
) -> None:
    captures = context.captures
    try:
        validated = validate_web_shell_compatibility_record_bytes(
            captures["compatibility_record"].contents,
            compatibility_lock_bytes=captures["compatibility_lock"].contents,
            shell_archive_bytes=captures["shell_archive"].contents,
            integration_contract_bytes=captures["integration_contract"].contents,
            browser_runtime_coordinates=context.safari.as_dict(),
            dependency_npm_cache=artifact_workspace.selected_npm_cache,
            dependency_node_modules=artifact_workspace.selected_node_modules,
            expected_record_sha256=captures["compatibility_record"].sha256,
            _project_legal_policy=_project_legal_policy,
        )
    except WebShellCompatibilityError as exc:
        raise WebShellAcceptanceError(
            "Web Shell accessibility compatibility record is invalid"
        ) from exc
    if validated.canonical_bytes != captures["compatibility_record"].contents:
        raise WebShellAcceptanceError("Web Shell accessibility compatibility record changed")


def _load_lock(path: Path) -> Mapping[str, object]:
    try:
        return load_compatibility_lock(_canonical_file(path, label="compatibility lock"))
    except Exception as exc:
        if isinstance(exc, WebShellAcceptanceError):
            raise
        raise WebShellAcceptanceError("Web Shell compatibility lock is invalid") from exc


def _require_runtime_pin(source_pins: Mapping[str, object], runtime_pin: str) -> None:
    core = source_pins.get("core")
    if type(core) is not dict or core.get("commit") != runtime_pin:
        raise WebShellAcceptanceError("Web Shell runtime pin differs from the lock")


def _require_repositories(
    repositories: Mapping[str, Path],
    source_pins: Mapping[str, object],
) -> None:
    role_to_pin = {
        "ollama_provider": "ollama_provider",
        "openai_provider": "openai_provider",
        "public_text_link_filter": "public_text_link_filter",
        "spatial_local_lexical": "spatial_local_lexical",
        "agentic_engine": "agentic_engine",
        "memory": "memory",
        "macos_computer": "macos_computer_resource",
    }
    if set(repositories) != set(role_to_pin):
        raise WebShellAcceptanceError("Web Shell repository-role inventory is invalid")
    for role, pin_id in role_to_pin.items():
        coordinate = source_pins.get(pin_id)
        commit = coordinate.get("commit") if type(coordinate) is dict else None
        if type(commit) is not str:
            raise WebShellAcceptanceError("Web Shell source coordinate is invalid")
        try:
            verify_exact_pinned_worktree(
                _canonical_directory(repositories[role], label=role),
                commit,
                f"Web Shell {role}",
            )
        except ReleaseValidationError as exc:
            raise WebShellAcceptanceError("Web Shell source repository differs") from exc


def _require_locked_host(lock: Mapping[str, object]) -> None:
    expected = {
        "operating_system": "macos",
        "operating_system_version": QUALIFIED_MACOS_VERSION,
        "operating_system_build": QUALIFIED_MACOS_BUILD,
        "architecture": QUALIFIED_MACHINE,
    }
    host = lock.get("qualified_host")
    if type(host) is not dict or any(host.get(key) != value for key, value in expected.items()):
        raise WebShellAcceptanceError("Web Shell host differs from the compatibility lock")


def _capture_qualified_safari(
    supplied: SafariRuntimeCoordinates | None,
) -> SafariRuntimeCoordinates:
    try:
        coordinates = (
            capture_safari_runtime_coordinates(timeout_seconds=10.0)
            if supplied is None
            else supplied
        )
    except WebShellBrowserError as exc:
        raise WebShellAcceptanceError("stable Safari runtime is unavailable") from exc
    if (
        type(coordinates) is not SafariRuntimeCoordinates
        or coordinates.safari_version != EXPECTED_SAFARI_VERSION
        or coordinates.safari_build != EXPECTED_SAFARI_BUILD
        or coordinates.safari_bundle_identifier != EXPECTED_SAFARI_BUNDLE_ID
    ):
        raise WebShellAcceptanceError("stable Safari runtime is outside the fixed RC target")
    return coordinates


def _canonical_file(path: Path, *, label: str) -> Path:
    if not isinstance(path, Path) or not path.is_absolute():
        raise WebShellAcceptanceError(f"{label} path must be absolute")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise WebShellAcceptanceError(f"{label} is unavailable") from exc
    if resolved != path or path.is_symlink() or not path.is_file():
        raise WebShellAcceptanceError(f"{label} must be a canonical regular file")
    return resolved


def _canonical_directory(path: Path, *, label: str) -> Path:
    if not isinstance(path, Path) or not path.is_absolute():
        raise WebShellAcceptanceError(f"{label} path must be absolute")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise WebShellAcceptanceError(f"{label} is unavailable") from exc
    if resolved != path or path.is_symlink() or not path.is_dir():
        raise WebShellAcceptanceError(f"{label} must be a canonical directory")
    return resolved


def _require_digest(value: object, *, label: str) -> str:
    if type(value) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}", value) is None:
        raise WebShellAcceptanceError(f"Web Shell {label} digest is invalid")
    return value


__all__ = (
    "AccessibilityPreparationIdentity",
    "AccessibilityReviewPreparationSpec",
    "COORDINATES_FILENAME",
    "ORDINARY_EVIDENCE_FILENAME",
    "REDUCED_EVIDENCE_FILENAME",
    "prepare_accessibility_review",
    "prepare_accessibility_review_inputs",
)
