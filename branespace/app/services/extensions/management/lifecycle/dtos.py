from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PluginSourceErrorResult:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class PluginSourceConflictResult:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class PluginPreviewDescriptor:
    """Alternative text and a derived binding to the inspected source and declaration."""

    alt: str
    descriptor_digest: str


@dataclass(frozen=True)
class PluginPreviewImage:
    content: bytes
    media_type: str


@dataclass(frozen=True)
class PluginListEntry:
    plugin_id: str
    name: str
    version: str
    source_discovered: bool
    manifest_path: str | None
    source_version: str | None
    source_manifest_digest: str | None
    installed: bool | None
    lifecycle_version: str | None
    lifecycle_state: str | None
    enabled: bool | None
    activated: bool = False
    installed_release_activated: bool = False
    activation_failure_code: str | None = None
    runtime_loaded: bool = False
    summary: str | None = None
    description: str | None = None
    source_only: bool = False
    preview: PluginPreviewDescriptor | None = None


@dataclass(frozen=True)
class PluginLifecycleExpectedIdentity:
    source_version: str | None
    source_manifest_digest: str | None
    lifecycle_version: str | None
    lifecycle_state: str | None


@dataclass(frozen=True)
class PluginListResult:
    app_home: Path
    source_roots: tuple[Path, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSourceErrorResult, ...]
    source_conflicts: tuple[PluginSourceConflictResult, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    activation_error: str | None
    entries: tuple[PluginListEntry, ...]


@dataclass(frozen=True)
class PluginInstallResult:
    plugin_id: str
    name: str
    version: str
    state: str
    enabled: bool
    already_installed: bool
    release_replaced: bool


@dataclass(frozen=True)
class PluginLifecycleChangeResult:
    plugin_id: str
    name: str
    version: str
    state: str | None
    enabled: bool
    changed: bool
    managed_skill_manifest_digest: str | None = None


@dataclass(frozen=True)
class PluginActivationCommandResult:
    plugin_id: str
    name: str
    version: str
    activated: bool
    already_activated: bool
    event_appended: bool
    manifest_path: str | None
    manifest_digest: str | None
    runtime_artifact_revision: str | None = None
    failure_code: str | None = None
    failure_detail: str | None = None
    managed_skill_manifest_digest: str | None = None


@dataclass(frozen=True)
class PluginPreflightBlockerResult:
    code: str
    detail: str


@dataclass(frozen=True)
class PluginPreflightEntry:
    plugin_id: str
    name: str
    lifecycle_state: str
    lifecycle_version: str
    preflight_state: str
    manifest_version: str | None
    manifest_path: str | None
    blockers: tuple[PluginPreflightBlockerResult, ...]


@dataclass(frozen=True)
class PluginPreflightResult:
    app_home: Path
    source_roots: tuple[Path, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSourceErrorResult, ...]
    source_conflicts: tuple[PluginSourceConflictResult, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    eligible_count: int
    blocked_count: int
    skipped_count: int
    entries: tuple[PluginPreflightEntry, ...]
