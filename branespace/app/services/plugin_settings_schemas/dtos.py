from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PluginSettingsSchemaSourceErrorResult:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class PluginSettingsSchemaSourceConflictResult:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class PluginSettingsSchemaResult:
    plugin_id: str
    schema: Any


@dataclass(frozen=True)
class PluginSettingsActionOperationContractReferenceResult:
    steward_plugin_id: str
    contract_id: str
    contract_digest: str


@dataclass(frozen=True)
class PluginSettingsActionResult:
    schema_id: str
    plugin_id: str
    id: str
    label: str
    description: str
    placement: str
    operation_contract_reference: PluginSettingsActionOperationContractReferenceResult
    host_command_name: str | None


@dataclass(frozen=True)
class PluginSettingsSchemaCatalogResult:
    source_roots: tuple[Path, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSettingsSchemaSourceErrorResult, ...]
    source_conflicts: tuple[PluginSettingsSchemaSourceConflictResult, ...]
    declared_count: int
    schemas: tuple[PluginSettingsSchemaResult, ...]
    settings_action_count: int
    settings_actions: tuple[PluginSettingsActionResult, ...]
