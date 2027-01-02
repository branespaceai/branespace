from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class ActivatedContractSourceErrorProjection:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class ActivatedContractSourceConflictProjection:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class ActivatedPluginProjection:
    plugin_id: str
    name: str
    version: str
    manifest_path: str
    manifest_digest: str


@dataclass(frozen=True)
class ActivatedCapabilityDeclarationProjection:
    capability_name: str
    plugin_id: str
    direction: str
    risk_class: str | None


@dataclass(frozen=True)
class ActivatedPluginContractDeclarationProjection:
    kind: str
    contract_name: str
    plugin_id: str


@dataclass(frozen=True)
class ActivatedPluginSettingsSchemaProjection:
    plugin_id: str
    schema: dict[str, Any]


@dataclass(frozen=True)
class ActivatedPluginConnectionTypeProjection:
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
class ActivatedPluginContractCatalogProjection:
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[ActivatedContractSourceErrorProjection, ...]
    source_conflicts: tuple[ActivatedContractSourceConflictProjection, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    activation_error: str | None
    activated_plugin_count: int
    activated_plugins: tuple[ActivatedPluginProjection, ...]
    declared_contract_count: int
    brane_type_count: int
    relation_type_count: int
    event_type_count: int
    projection_count: int
    stream_count: int
    contracts: tuple[ActivatedPluginContractDeclarationProjection, ...]
    capability_declared_count: int
    capability_provided_count: int
    capability_required_count: int
    capabilities: tuple[ActivatedCapabilityDeclarationProjection, ...]
    settings_schema_count: int
    settings_schemas: tuple[ActivatedPluginSettingsSchemaProjection, ...]
    connection_type_count: int
    connection_types: tuple[ActivatedPluginConnectionTypeProjection, ...]


class ActivatedPluginContractReader(Protocol):
    def list_activated_plugin_contracts(
        self,
    ) -> ActivatedPluginContractCatalogProjection: ...


@dataclass(frozen=True)
class PluginContractSourceErrorProjection:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class PluginContractSourceConflictProjection:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class PluginContractDeclarationProjection:
    kind: str
    contract_name: str
    plugin_id: str


@dataclass(frozen=True)
class CapabilityContractPackageProjection:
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
class CapabilityContractReferenceProjection:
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
class CapabilityContractDiagnosticProjection:
    code: str
    declared_steward_plugin_id: str
    component_role: str
    component_id: str
    affected_contract_ids: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class PluginContractCatalogProjection:
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginContractSourceErrorProjection, ...]
    source_conflicts: tuple[PluginContractSourceConflictProjection, ...]
    declared_count: int
    brane_type_count: int
    relation_type_count: int
    event_type_count: int
    projection_count: int
    stream_count: int
    declarations: tuple[PluginContractDeclarationProjection, ...]
    capability_contract_package_count: int
    capability_contract_packages: tuple[CapabilityContractPackageProjection, ...]
    capability_contract_reference_count: int
    capability_contract_references: tuple[CapabilityContractReferenceProjection, ...]
    capability_contract_diagnostic_count: int
    capability_contract_diagnostics: tuple[CapabilityContractDiagnosticProjection, ...]
    capability_contract_catalog_structurally_valid: bool
    capability_contract_all_references_resolved: bool


class PluginContractCatalogProjectionLimitExceeded(ValueError):
    """Raised when the complete catalog cannot fit the HTTP projection budget."""


class PluginContractCatalogReader(Protocol):
    def list_plugin_contracts(self) -> PluginContractCatalogProjection: ...


class PluginSettingsServiceRejected(RuntimeError):
    """Base class for a bounded plugin-settings surface rejection."""


class PluginSettingsNotFound(PluginSettingsServiceRejected):
    """Raised when the requested plugin has no stored settings document."""


class PluginSettingsRevisionConflict(PluginSettingsServiceRejected):
    """Raised when a replacement names a revision that is no longer current."""


class PluginSettingsReleaseReviewRequired(PluginSettingsServiceRejected):
    """The saved settings failed the release compatibility check before the write."""


class PluginSettingsValidationRejected(PluginSettingsServiceRejected):
    """Raised when a replacement fails typed settings admission."""


class PluginSettingsUnavailable(PluginSettingsServiceRejected):
    """Raised when the settings service cannot safely answer the request."""


class PluginSettingsOutcomeUnknown(PluginSettingsServiceRejected):
    """A settings mutation may have committed; read current state before retrying."""


@dataclass(frozen=True)
class PluginSettingsProjection:
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    revision: str
    settings: Mapping[str, Any]
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class PluginSettingsListProjection:
    limit: int
    returned_count: int
    snapshots: tuple[PluginSettingsProjection, ...]


class PluginSettingsEndpoint(Protocol):
    def list_plugin_settings(self, *, limit: int) -> PluginSettingsListProjection: ...

    def get_plugin_settings(self, *, plugin_id: str) -> PluginSettingsProjection: ...

    def replace_plugin_settings(
        self,
        *,
        plugin_id: str,
        expected_revision: str | None,
        expected_manifest_digest: str | None = None,
        settings: Mapping[str, Any],
    ) -> PluginSettingsProjection: ...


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


@dataclass(frozen=True)
class PluginSourceErrorProjection:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class PluginSourceConflictProjection:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class PluginPreviewProjection:
    alt: str
    descriptor_digest: str


@dataclass(frozen=True)
class PluginPreviewContentProjection:
    content: bytes
    media_type: str


@dataclass(frozen=True)
class PluginListEntryProjection:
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
    runtime_loaded: bool

    installed_release_activated: bool = False
    summary: str | None = None
    description: str | None = None
    runtime_reconciliation_required: bool | None = None
    source_only: bool = False
    preview: PluginPreviewProjection | None = None
    bundled_starter: bool = False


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

    def read_plugin_preview(
        self, *, plugin_id: str, descriptor_digest: str
    ) -> PluginPreviewContentProjection | None: ...


class PluginPreflightReader(Protocol):
    def preflight(self) -> PluginPreflightProjection: ...


class PluginLifecycleCommandRejected(RuntimeError):
    """Raised when a lifecycle transition is invalid for the current state."""


class PluginLifecycleAgentActivityRejected(PluginLifecycleCommandRejected):
    """Refused before lifecycle effects because agents have pending work."""


class PluginLifecycleIdentityConflict(RuntimeError):
    """Raised when the echoed catalog identity is no longer current."""


@dataclass(frozen=True)
class PluginInstallCommandProjection:
    plugin_id: str
    name: str
    version: str
    state: str
    enabled: bool
    already_installed: bool
    release_replaced: bool


@dataclass(frozen=True)
class PluginLifecycleChangeProjection:
    plugin_id: str
    name: str
    version: str
    state: str | None
    enabled: bool
    changed: bool
    managed_skill_manifest_digest: str | None = None


@dataclass(frozen=True)
class PluginActivationCommandProjection:
    plugin_id: str
    name: str
    version: str
    activated: bool
    already_activated: bool
    event_appended: bool
    manifest_path: str | None
    manifest_digest: str | None
    runtime_artifact_revision: str | None
    failure_code: str | None
    failure_detail: str | None
    runtime_reconciliation_required: bool = False
    managed_skill_manifest_digest: str | None = None


@dataclass(frozen=True)
class PluginRecordPreparationProjection:
    request_id: str
    monitor_token: str = field(repr=False)
    plugin_id: str
    name: str
    version: str
    manifest_digest: str
    runtime_artifact_revision: str | None


class PluginPreparationStatusReader(Protocol):
    shell_origin: str
    listener_host: str

    def status(self, token: str) -> dict | None: ...

    def claim(self, token: str) -> dict | None: ...


class PluginLifecycleCommand(Protocol):
    def install(
        self,
        *,
        plugin_id: str,
        expected_source_version: str | None,
        expected_source_manifest_digest: str | None,
        expected_lifecycle_version: str | None,
        expected_lifecycle_state: str | None,
    ) -> PluginInstallCommandProjection: ...

    def enable(
        self,
        *,
        plugin_id: str,
        expected_source_version: str | None,
        expected_source_manifest_digest: str | None,
        expected_lifecycle_version: str | None,
        expected_lifecycle_state: str | None,
    ) -> PluginLifecycleChangeProjection: ...

    def disable(
        self,
        *,
        plugin_id: str,
        expected_source_version: str | None,
        expected_source_manifest_digest: str | None,
        expected_lifecycle_version: str | None,
        expected_lifecycle_state: str | None,
    ) -> PluginLifecycleChangeProjection: ...

    def uninstall(
        self,
        *,
        plugin_id: str,
        expected_source_version: str | None,
        expected_source_manifest_digest: str | None,
        expected_lifecycle_version: str | None,
        expected_lifecycle_state: str | None,
    ) -> PluginLifecycleChangeProjection: ...

    def activate(
        self,
        *,
        plugin_id: str,
        expected_source_version: str | None,
        expected_source_manifest_digest: str | None,
        expected_lifecycle_version: str | None,
        expected_lifecycle_state: str | None,
        monitor_token: str | None = None,
    ) -> PluginActivationCommandProjection | PluginRecordPreparationProjection: ...
