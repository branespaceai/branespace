from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ActivatedContractSourceErrorResult:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class ActivatedContractSourceConflictResult:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class ActivatedPluginResult:
    plugin_id: str
    name: str
    version: str
    manifest_path: str
    manifest_digest: str


@dataclass(frozen=True)
class ActivatedCapabilityDeclarationResult:
    capability_name: str
    plugin_id: str
    direction: str
    risk_class: str | None


@dataclass(frozen=True)
class ActivatedPluginContractDeclarationResult:
    kind: str
    contract_name: str
    plugin_id: str


@dataclass(frozen=True)
class ActivatedPluginSettingsSchemaResult:
    plugin_id: str
    schema: dict[str, Any]


@dataclass(frozen=True)
class ActivatedPluginConnectionTypeResult:
    plugin_id: str
    connection_type_id: str
    display_name: str
    aliases: tuple[str, ...]
    settings_schema: dict[str, Any]
    secret_requirements: dict[str, dict[str, Any]]
    advertised_roles: tuple[str, ...]
    default_recommended: bool
    digest: str


@dataclass(frozen=True)
class ActivatedPluginContractCatalogResult:
    source_roots: tuple[Path, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[ActivatedContractSourceErrorResult, ...]
    source_conflicts: tuple[ActivatedContractSourceConflictResult, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    activation_error: str | None
    activated_plugin_count: int
    activated_plugins: tuple[ActivatedPluginResult, ...]
    declared_contract_count: int
    brane_type_count: int
    relation_type_count: int
    event_type_count: int
    projection_count: int
    stream_count: int
    contracts: tuple[ActivatedPluginContractDeclarationResult, ...]
    capability_declared_count: int
    capability_provided_count: int
    capability_required_count: int
    capabilities: tuple[ActivatedCapabilityDeclarationResult, ...]
    settings_schema_count: int
    settings_schemas: tuple[ActivatedPluginSettingsSchemaResult, ...]
    connection_type_count: int
    connection_types: tuple[ActivatedPluginConnectionTypeResult, ...]
