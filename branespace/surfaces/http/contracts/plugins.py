from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PluginSourceErrorProjection:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class PluginSourceConflictProjection:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class PluginListEntryProjection:
    plugin_id: str
    name: str
    version: str
    source_discovered: bool
    manifest_path: str | None
    installed: bool | None
    lifecycle_state: str | None
    enabled: bool | None
    activated: bool
    runtime_loaded: bool


@dataclass(frozen=True)
class PluginListProjection:
    app_home: str
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSourceErrorProjection, ...]
    source_conflicts: tuple[PluginSourceConflictProjection, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    activation_error: str | None
    entries: tuple[PluginListEntryProjection, ...]


@dataclass(frozen=True)
class PluginPreflightBlockerProjection:
    code: str
    detail: str


@dataclass(frozen=True)
class PluginPreflightEntryProjection:
    plugin_id: str
    name: str
    lifecycle_state: str
    lifecycle_version: str
    preflight_state: str
    manifest_version: str | None
    manifest_path: str | None
    blockers: tuple[PluginPreflightBlockerProjection, ...]


@dataclass(frozen=True)
class PluginPreflightProjection:
    app_home: str
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSourceErrorProjection, ...]
    source_conflicts: tuple[PluginSourceConflictProjection, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    eligible_count: int
    blocked_count: int
    skipped_count: int
    entries: tuple[PluginPreflightEntryProjection, ...]


class PluginListReader(Protocol):
    def list_plugins(self) -> PluginListProjection: ...


class PluginPreflightReader(Protocol):
    def preflight(self) -> PluginPreflightProjection: ...
