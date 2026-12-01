"""Immutable contracts shared by fixed Web Shell acceptance phases."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from branespace.app.runtime.web_shell.installed_core import CapturedReleaseFile
from tools.release_dependency_install.artifacts import CoreArtifactSnapshot
from tools.web_shell.acceptance.web_shell_acceptance_diagnostics import WebShellDiagnosticSession
from tools.web_shell.acceptance.web_shell_acceptance_phase_evidence import phase_evidence
from tools.web_shell_browser_support.web_shell_browser import SafariRuntimeCoordinates

if TYPE_CHECKING:
    from tools.web_shell.artifact.artifact_workspace import (
        WebShellArtifactQualificationWorkspace,
    )


@dataclass(frozen=True, slots=True)
class WebShellAcceptanceSpec:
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
    accessibility_review: Path
    accessibility_review_signature: Path | None
    rollback_record: Path
    diagnostic_directory: Path
    repositories: Mapping[str, Path] = field(repr=False)
    result: Path
    chrome_history_row: Path | None = None
    expected_chrome_history_row_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class AcceptanceContext:
    spec: WebShellAcceptanceSpec = field(repr=False)
    lock: Mapping[str, object] = field(repr=False)
    captures: Mapping[str, CapturedReleaseFile] = field(repr=False)
    artifact_snapshot: CoreArtifactSnapshot = field(repr=False)
    source_pins: Mapping[str, object]
    safari: SafariRuntimeCoordinates
    diagnostics: WebShellDiagnosticSession = field(repr=False)
    artifact_workspace: WebShellArtifactQualificationWorkspace | None = field(
        default=None,
        repr=False,
    )
    installed_python: Path | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class QualificationOutcome:
    """Closed aggregate produced only after every fixed phase passed."""

    builds: Mapping[str, object]
    artifact_manifest_sha256: str
    qualified_build_receipt_sha256: str
    row_evidence_sha256: Mapping[str, str]
    browser_session_summary: Mapping[str, object]
    privacy_scan_sha256: str
    lifecycle_evidence_sha256: str
    orphan_child_count: int
    orphan_listener_count: int


PhaseExecutor = Callable[[AcceptanceContext], QualificationOutcome]
PhaseImplementation = Callable[[AcceptanceContext], Mapping[str, object]]


__all__ = (
    "AcceptanceContext",
    "PhaseExecutor",
    "PhaseImplementation",
    "QualificationOutcome",
    "WebShellAcceptanceSpec",
    "phase_evidence",
)
