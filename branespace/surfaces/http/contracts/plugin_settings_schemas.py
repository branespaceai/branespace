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
class PluginSettingsActionOperationContractReferenceProjection:
    steward_plugin_id: str
    contract_id: str
    contract_digest: str


@dataclass(frozen=True)
class PluginSettingsActionProjection:
    schema_id: str
    plugin_id: str
    id: str
    label: str
    description: str
    placement: str
    operation_contract_reference: PluginSettingsActionOperationContractReferenceProjection
    host_command_name: str | None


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
    settings_action_count: int
    settings_actions: tuple[PluginSettingsActionProjection, ...]


class PluginSettingsSchemaCatalogReader(Protocol):
    def list_plugin_settings_schemas(self) -> PluginSettingsSchemaCatalogProjection: ...
