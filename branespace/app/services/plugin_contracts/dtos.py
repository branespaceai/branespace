from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PluginContractSourceErrorResult:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class PluginContractSourceConflictResult:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class PluginContractDeclarationResult:
    kind: str
    contract_name: str
    plugin_id: str


@dataclass(frozen=True)
class CapabilityContractPackageResult:
    source_root: str
    manifest_path: str
    declared_steward_plugin_id: str
    contract_id: str
    capability_name: str
    contract_digest: str
    profile_id: str
    media_type: str
    semantic_profile_digest: str
    request_schema_id: str
    request_schema_language: str
    request_schema_digest: str
    response_schema_id: str
    response_schema_language: str
    response_schema_digest: str


@dataclass(frozen=True)
class CapabilityContractReferenceResult:
    source_root: str
    manifest_path: str
    declaring_plugin_id: str
    direction: str
    capability_name: str
    declared_steward_plugin_id: str
    contract_id: str
    declared_contract_digest: str
    available_contract_digest: str | None
    reference_resolved: bool
    failure_codes: tuple[str, ...]


@dataclass(frozen=True)
class CapabilityContractDiagnosticResult:
    code: str
    declared_steward_plugin_id: str
    component_role: str
    component_id: str
    affected_contract_ids: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class PluginContractCatalogResult:
    source_roots: tuple[Path, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginContractSourceErrorResult, ...]
    source_conflicts: tuple[PluginContractSourceConflictResult, ...]
    declared_count: int
    brane_type_count: int
    relation_type_count: int
    event_type_count: int
    projection_count: int
    stream_count: int
    declarations: tuple[PluginContractDeclarationResult, ...]
    capability_contract_package_count: int
    capability_contract_packages: tuple[CapabilityContractPackageResult, ...]
    capability_contract_reference_count: int
    capability_contract_references: tuple[CapabilityContractReferenceResult, ...]
    capability_contract_diagnostic_count: int
    capability_contract_diagnostics: tuple[CapabilityContractDiagnosticResult, ...]
    capability_contract_catalog_structurally_valid: bool
    capability_contract_all_references_resolved: bool
