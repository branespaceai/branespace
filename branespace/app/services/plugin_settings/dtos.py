from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, repr=False, slots=True)
class PluginSettingsSnapshotResult:
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    revision: str
    settings: Mapping[str, Any]
    created_at: str
    updated_at: str


@dataclass(frozen=True, repr=False, slots=True)
class PluginSettingsInspectResult:
    app_home: Path
    snapshot: PluginSettingsSnapshotResult


@dataclass(frozen=True, repr=False, slots=True)
class PluginSettingsListResult:
    app_home: Path
    limit: int
    returned_count: int
    snapshots: tuple[PluginSettingsSnapshotResult, ...]
