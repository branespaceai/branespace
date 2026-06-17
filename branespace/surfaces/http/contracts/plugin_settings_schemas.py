from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class PluginSettingsSchemaSourceErrorProjection:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class PluginSettingsSchemaSourceConflictProjection:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class PluginSettingsSchemaProjection:
    plugin_id: str
    schema: Any


@dataclass(frozen=True)
class PluginSettingsSchemaCatalogProjection:
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSettingsSchemaSourceErrorProjection, ...]
    source_conflicts: tuple[PluginSettingsSchemaSourceConflictProjection, ...]
    declared_count: int
    schemas: tuple[PluginSettingsSchemaProjection, ...]


class PluginSettingsSchemaCatalogReader(Protocol):
    def list_plugin_settings_schemas(self) -> PluginSettingsSchemaCatalogProjection: ...
