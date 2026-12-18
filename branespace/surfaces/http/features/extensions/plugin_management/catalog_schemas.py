from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ActivatedContractSourceErrorResponse(BaseModel):
    manifest_path: str
    message: str


class ActivatedContractSourceConflictResponse(BaseModel):
    canonical_id: str
    manifest_paths: tuple[str, ...]


class ActivatedPluginResponse(BaseModel):
    plugin_id: str
    name: str
    version: str
    manifest_path: str
    manifest_digest: str


class ActivatedCapabilityDeclarationResponse(BaseModel):
    capability_name: str
    plugin_id: str
    direction: str
    risk_class: str | None


class ActivatedPluginContractDeclarationResponse(BaseModel):
    kind: str
    contract_name: str
    plugin_id: str


class ActivatedPluginSettingsSchemaResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    plugin_id: str
    settings_schema: dict[str, Any] = Field(alias="schema")


class ActivatedPluginConnectionTypeResponse(BaseModel):
    plugin_id: str
    connection_type_id: str
    display_name: str
    aliases: tuple[str, ...]
    settings_schema: dict[str, Any]
    secret_requirements: dict[str, dict[str, Any]]
    advertised_roles: tuple[str, ...]
    default_recommended: bool
    digest: str


class ActivatedPluginContractCatalogResponse(BaseModel):
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[ActivatedContractSourceErrorResponse, ...]
    source_conflicts: tuple[ActivatedContractSourceConflictResponse, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    activation_error: str | None
    activated_plugin_count: int
    activated_plugins: tuple[ActivatedPluginResponse, ...]
    declared_contract_count: int
    brane_type_count: int
    relation_type_count: int
    event_type_count: int
    projection_count: int
    stream_count: int
    contracts: tuple[ActivatedPluginContractDeclarationResponse, ...]
    capability_declared_count: int
    capability_provided_count: int
    capability_required_count: int
    capabilities: tuple[ActivatedCapabilityDeclarationResponse, ...]
    settings_schema_count: int
    settings_schemas: tuple[ActivatedPluginSettingsSchemaResponse, ...]
    connection_type_count: int
    connection_types: tuple[ActivatedPluginConnectionTypeResponse, ...]


class PluginContractSourceErrorResponse(BaseModel):
    manifest_path: str
    message: str


class PluginContractSourceConflictResponse(BaseModel):
    canonical_id: str
    manifest_paths: tuple[str, ...]


class PluginContractDeclarationResponse(BaseModel):
    kind: str
    contract_name: str
    plugin_id: str


class CapabilityContractPackageResponse(BaseModel):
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


class CapabilityContractReferenceResponse(BaseModel):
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


class CapabilityContractDiagnosticResponse(BaseModel):
    code: str
    declared_steward_plugin_id: str
    component_role: str
    component_id: str
    affected_contract_ids: tuple[str, ...]
    detail: str


class PluginContractCatalogResponse(BaseModel):
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginContractSourceErrorResponse, ...]
    source_conflicts: tuple[PluginContractSourceConflictResponse, ...]
    declared_count: int
    brane_type_count: int
    relation_type_count: int
    event_type_count: int
    projection_count: int
    stream_count: int
    declarations: tuple[PluginContractDeclarationResponse, ...]
    capability_contract_package_count: int
    capability_contract_packages: tuple[CapabilityContractPackageResponse, ...]
    capability_contract_reference_count: int
    capability_contract_references: tuple[CapabilityContractReferenceResponse, ...]
    capability_contract_diagnostic_count: int
    capability_contract_diagnostics: tuple[CapabilityContractDiagnosticResponse, ...]
    capability_contract_catalog_structurally_valid: bool
    capability_contract_all_references_resolved: bool


class PluginSourceErrorResponse(BaseModel):
    manifest_path: str
    message: str


class PluginSourceConflictResponse(BaseModel):
    canonical_id: str
    manifest_paths: tuple[str, ...]


class PluginPreviewResponse(BaseModel):
    alt: str
    descriptor_digest: str


class PluginListEntryResponse(BaseModel):
    summary: str | None = None
    description: str | None = None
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
    activated: bool
    installed_release_activated: bool
    runtime_loaded: bool
    runtime_reconciliation_required: bool | None = None
    source_only: bool = False
    bundled_starter: bool = Field(default=False, exclude_if=lambda value: not value)
    preview: PluginPreviewResponse | None = None


class PluginListResponse(BaseModel):
    app_home: str
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSourceErrorResponse, ...]
    source_conflicts: tuple[PluginSourceConflictResponse, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    activation_error: str | None
    entries: tuple[PluginListEntryResponse, ...]


class PluginPreflightBlockerResponse(BaseModel):
    code: str
    detail: str


class PluginPreflightEntryResponse(BaseModel):
    plugin_id: str
    name: str
    lifecycle_state: str
    lifecycle_version: str
    preflight_state: str
    manifest_version: str | None
    manifest_path: str | None
    blockers: tuple[PluginPreflightBlockerResponse, ...]


class PluginPreflightResponse(BaseModel):
    app_home: str
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSourceErrorResponse, ...]
    source_conflicts: tuple[PluginSourceConflictResponse, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    eligible_count: int
    blocked_count: int
    skipped_count: int
    entries: tuple[PluginPreflightEntryResponse, ...]
