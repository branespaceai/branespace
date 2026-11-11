from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    ActivatedCapabilityDeclarationProjection,
    ActivatedContractSourceConflictProjection,
    ActivatedContractSourceErrorProjection,
    ActivatedPluginConnectionTypeProjection,
    ActivatedPluginContractCatalogProjection,
    ActivatedPluginContractDeclarationProjection,
    ActivatedPluginProjection,
    ActivatedPluginSettingsSchemaProjection,
    CapabilityContractDiagnosticProjection,
    CapabilityContractPackageProjection,
    CapabilityContractReferenceProjection,
    PluginContractCatalogProjection,
    PluginContractDeclarationProjection,
    PluginContractSourceConflictProjection,
    PluginContractSourceErrorProjection,
    PluginListEntryProjection,
    PluginListProjection,
    PluginPreflightBlockerProjection,
    PluginPreflightEntryProjection,
    PluginPreflightProjection,
    PluginPreviewProjection,
    PluginSourceConflictProjection,
    PluginSourceErrorProjection,
)


class ActivatedContractSourceErrorResponse(BaseModel):
    manifest_path: str
    message: str

    @classmethod
    def from_projection(
        cls,
        error: ActivatedContractSourceErrorProjection,
    ) -> ActivatedContractSourceErrorResponse:
        return cls(manifest_path=error.manifest_path, message=error.message)


class ActivatedContractSourceConflictResponse(BaseModel):
    canonical_id: str
    manifest_paths: tuple[str, ...]

    @classmethod
    def from_projection(
        cls,
        conflict: ActivatedContractSourceConflictProjection,
    ) -> ActivatedContractSourceConflictResponse:
        return cls(canonical_id=conflict.canonical_id, manifest_paths=conflict.manifest_paths)


class ActivatedPluginResponse(BaseModel):
    plugin_id: str
    name: str
    version: str
    manifest_path: str
    manifest_digest: str

    @classmethod
    def from_projection(
        cls,
        plugin: ActivatedPluginProjection,
    ) -> ActivatedPluginResponse:
        return cls(
            plugin_id=plugin.plugin_id,
            name=plugin.name,
            version=plugin.version,
            manifest_path=plugin.manifest_path,
            manifest_digest=plugin.manifest_digest,
        )


class ActivatedCapabilityDeclarationResponse(BaseModel):
    capability_name: str
    plugin_id: str
    direction: str
    risk_class: str | None

    @classmethod
    def from_projection(
        cls,
        capability: ActivatedCapabilityDeclarationProjection,
    ) -> ActivatedCapabilityDeclarationResponse:
        return cls(
            capability_name=capability.capability_name,
            plugin_id=capability.plugin_id,
            direction=capability.direction,
            risk_class=capability.risk_class,
        )


class ActivatedPluginContractDeclarationResponse(BaseModel):
    kind: str
    contract_name: str
    plugin_id: str

    @classmethod
    def from_projection(
        cls,
        contract: ActivatedPluginContractDeclarationProjection,
    ) -> ActivatedPluginContractDeclarationResponse:
        return cls(
            kind=contract.kind,
            contract_name=contract.contract_name,
            plugin_id=contract.plugin_id,
        )


class ActivatedPluginSettingsSchemaResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    plugin_id: str
    settings_schema: dict[str, Any] = Field(alias="schema")

    @classmethod
    def from_projection(
        cls,
        schema: ActivatedPluginSettingsSchemaProjection,
    ) -> ActivatedPluginSettingsSchemaResponse:
        return cls(plugin_id=schema.plugin_id, settings_schema=schema.schema)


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

    @classmethod
    def from_projection(
        cls,
        connection_type: ActivatedPluginConnectionTypeProjection,
    ) -> ActivatedPluginConnectionTypeResponse:
        return cls(
            plugin_id=connection_type.plugin_id,
            connection_type_id=connection_type.connection_type_id,
            display_name=connection_type.display_name,
            aliases=connection_type.aliases,
            settings_schema=connection_type.settings_schema,
            secret_requirements=connection_type.secret_requirements,
            advertised_roles=connection_type.advertised_roles,
            default_recommended=connection_type.default_recommended,
            digest=connection_type.digest,
        )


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

    @classmethod
    def from_projection(
        cls,
        projection: ActivatedPluginContractCatalogProjection,
    ) -> ActivatedPluginContractCatalogResponse:
        return cls(
            source_roots=projection.source_roots,
            source_discovered_count=projection.source_discovered_count,
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            source_errors=tuple(
                ActivatedContractSourceErrorResponse.from_projection(error)
                for error in projection.source_errors
            ),
            source_conflicts=tuple(
                ActivatedContractSourceConflictResponse.from_projection(conflict)
                for conflict in projection.source_conflicts
            ),
            lifecycle_record_count=projection.lifecycle_record_count,
            lifecycle_error=projection.lifecycle_error,
            activation_error=projection.activation_error,
            activated_plugin_count=projection.activated_plugin_count,
            activated_plugins=tuple(
                ActivatedPluginResponse.from_projection(plugin)
                for plugin in projection.activated_plugins
            ),
            declared_contract_count=projection.declared_contract_count,
            brane_type_count=projection.brane_type_count,
            relation_type_count=projection.relation_type_count,
            event_type_count=projection.event_type_count,
            projection_count=projection.projection_count,
            stream_count=projection.stream_count,
            contracts=tuple(
                ActivatedPluginContractDeclarationResponse.from_projection(contract)
                for contract in projection.contracts
            ),
            capability_declared_count=projection.capability_declared_count,
            capability_provided_count=projection.capability_provided_count,
            capability_required_count=projection.capability_required_count,
            capabilities=tuple(
                ActivatedCapabilityDeclarationResponse.from_projection(capability)
                for capability in projection.capabilities
            ),
            settings_schema_count=projection.settings_schema_count,
            settings_schemas=tuple(
                ActivatedPluginSettingsSchemaResponse.from_projection(schema)
                for schema in projection.settings_schemas
            ),
            connection_type_count=projection.connection_type_count,
            connection_types=tuple(
                ActivatedPluginConnectionTypeResponse.from_projection(connection_type)
                for connection_type in projection.connection_types
            ),
        )


class PluginContractSourceErrorResponse(BaseModel):
    manifest_path: str
    message: str

    @classmethod
    def from_projection(
        cls,
        error: PluginContractSourceErrorProjection,
    ) -> PluginContractSourceErrorResponse:
        return cls(manifest_path=error.manifest_path, message=error.message)


class PluginContractSourceConflictResponse(BaseModel):
    canonical_id: str
    manifest_paths: tuple[str, ...]

    @classmethod
    def from_projection(
        cls,
        conflict: PluginContractSourceConflictProjection,
    ) -> PluginContractSourceConflictResponse:
        return cls(canonical_id=conflict.canonical_id, manifest_paths=conflict.manifest_paths)


class PluginContractDeclarationResponse(BaseModel):
    kind: str
    contract_name: str
    plugin_id: str

    @classmethod
    def from_projection(
        cls,
        declaration: PluginContractDeclarationProjection,
    ) -> PluginContractDeclarationResponse:
        return cls(
            kind=declaration.kind,
            contract_name=declaration.contract_name,
            plugin_id=declaration.plugin_id,
        )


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

    @classmethod
    def from_projection(
        cls,
        package: CapabilityContractPackageProjection,
    ) -> CapabilityContractPackageResponse:
        return cls(
            source_root=package.source_root,
            manifest_path=package.manifest_path,
            declared_steward_plugin_id=package.declared_steward_plugin_id,
            contract_id=package.contract_id,
            capability_name=package.capability_name,
            contract_digest=package.contract_digest,
            profile_id=package.profile_id,
            media_type=package.media_type,
            semantic_profile_digest=package.semantic_profile_digest,
            request_schema_id=package.request_schema_id,
            request_schema_language=package.request_schema_language,
            request_schema_digest=package.request_schema_digest,
            response_schema_id=package.response_schema_id,
            response_schema_language=package.response_schema_language,
            response_schema_digest=package.response_schema_digest,
        )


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

    @classmethod
    def from_projection(
        cls,
        reference: CapabilityContractReferenceProjection,
    ) -> CapabilityContractReferenceResponse:
        return cls(
            source_root=reference.source_root,
            manifest_path=reference.manifest_path,
            declaring_plugin_id=reference.declaring_plugin_id,
            direction=reference.direction,
            capability_name=reference.capability_name,
            declared_steward_plugin_id=reference.declared_steward_plugin_id,
            contract_id=reference.contract_id,
            declared_contract_digest=reference.declared_contract_digest,
            available_contract_digest=reference.available_contract_digest,
            reference_resolved=reference.reference_resolved,
            failure_codes=reference.failure_codes,
        )


class CapabilityContractDiagnosticResponse(BaseModel):
    code: str
    declared_steward_plugin_id: str
    component_role: str
    component_id: str
    affected_contract_ids: tuple[str, ...]
    detail: str

    @classmethod
    def from_projection(
        cls,
        diagnostic: CapabilityContractDiagnosticProjection,
    ) -> CapabilityContractDiagnosticResponse:
        return cls(
            code=diagnostic.code,
            declared_steward_plugin_id=diagnostic.declared_steward_plugin_id,
            component_role=diagnostic.component_role,
            component_id=diagnostic.component_id,
            affected_contract_ids=diagnostic.affected_contract_ids,
            detail=diagnostic.detail,
        )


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

    @classmethod
    def from_projection(
        cls,
        projection: PluginContractCatalogProjection,
    ) -> PluginContractCatalogResponse:
        return cls(
            source_roots=projection.source_roots,
            source_discovered_count=projection.source_discovered_count,
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            source_errors=tuple(
                PluginContractSourceErrorResponse.from_projection(error)
                for error in projection.source_errors
            ),
            source_conflicts=tuple(
                PluginContractSourceConflictResponse.from_projection(conflict)
                for conflict in projection.source_conflicts
            ),
            declared_count=projection.declared_count,
            brane_type_count=projection.brane_type_count,
            relation_type_count=projection.relation_type_count,
            event_type_count=projection.event_type_count,
            projection_count=projection.projection_count,
            stream_count=projection.stream_count,
            declarations=tuple(
                PluginContractDeclarationResponse.from_projection(declaration)
                for declaration in projection.declarations
            ),
            capability_contract_package_count=projection.capability_contract_package_count,
            capability_contract_packages=tuple(
                CapabilityContractPackageResponse.from_projection(package)
                for package in projection.capability_contract_packages
            ),
            capability_contract_reference_count=(projection.capability_contract_reference_count),
            capability_contract_references=tuple(
                CapabilityContractReferenceResponse.from_projection(reference)
                for reference in projection.capability_contract_references
            ),
            capability_contract_diagnostic_count=(projection.capability_contract_diagnostic_count),
            capability_contract_diagnostics=tuple(
                CapabilityContractDiagnosticResponse.from_projection(diagnostic)
                for diagnostic in projection.capability_contract_diagnostics
            ),
            capability_contract_catalog_structurally_valid=(
                projection.capability_contract_catalog_structurally_valid
            ),
            capability_contract_all_references_resolved=(
                projection.capability_contract_all_references_resolved
            ),
        )


class PluginSourceErrorResponse(BaseModel):
    manifest_path: str
    message: str

    @classmethod
    def from_projection(
        cls,
        error: PluginSourceErrorProjection,
    ) -> PluginSourceErrorResponse:
        return cls(manifest_path=error.manifest_path, message=error.message)


class PluginSourceConflictResponse(BaseModel):
    canonical_id: str
    manifest_paths: tuple[str, ...]

    @classmethod
    def from_projection(
        cls,
        conflict: PluginSourceConflictProjection,
    ) -> PluginSourceConflictResponse:
        return cls(canonical_id=conflict.canonical_id, manifest_paths=conflict.manifest_paths)


class PluginPreviewResponse(BaseModel):
    alt: str
    descriptor_digest: str

    @classmethod
    def from_projection(cls, preview: PluginPreviewProjection) -> PluginPreviewResponse:
        return cls(alt=preview.alt, descriptor_digest=preview.descriptor_digest)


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
    preview: PluginPreviewResponse | None = None

    @classmethod
    def from_projection(
        cls,
        entry: PluginListEntryProjection,
    ) -> PluginListEntryResponse:
        return cls(
            summary=entry.summary,
            description=entry.description,
            plugin_id=entry.plugin_id,
            name=entry.name,
            version=entry.version,
            source_discovered=entry.source_discovered,
            manifest_path=entry.manifest_path,
            source_version=entry.source_version,
            source_manifest_digest=entry.source_manifest_digest,
            installed=entry.installed,
            lifecycle_version=entry.lifecycle_version,
            lifecycle_state=entry.lifecycle_state,
            enabled=entry.enabled,
            activated=entry.activated,
            installed_release_activated=entry.installed_release_activated,
            runtime_loaded=entry.runtime_loaded,
            runtime_reconciliation_required=entry.runtime_reconciliation_required,
            source_only=entry.source_only,
            preview=(
                None
                if entry.preview is None
                else PluginPreviewResponse.from_projection(entry.preview)
            ),
        )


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

    @classmethod
    def from_projection(
        cls,
        projection: PluginListProjection,
    ) -> PluginListResponse:
        return cls(
            app_home=projection.app_home,
            source_roots=projection.source_roots,
            source_discovered_count=projection.source_discovered_count,
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            source_errors=tuple(
                PluginSourceErrorResponse.from_projection(error)
                for error in projection.source_errors
            ),
            source_conflicts=tuple(
                PluginSourceConflictResponse.from_projection(conflict)
                for conflict in projection.source_conflicts
            ),
            lifecycle_record_count=projection.lifecycle_record_count,
            lifecycle_error=projection.lifecycle_error,
            activation_error=projection.activation_error,
            entries=tuple(
                PluginListEntryResponse.from_projection(entry) for entry in projection.entries
            ),
        )


class PluginPreflightBlockerResponse(BaseModel):
    code: str
    detail: str

    @classmethod
    def from_projection(
        cls,
        blocker: PluginPreflightBlockerProjection,
    ) -> PluginPreflightBlockerResponse:
        return cls(code=blocker.code, detail=blocker.detail)


class PluginPreflightEntryResponse(BaseModel):
    plugin_id: str
    name: str
    lifecycle_state: str
    lifecycle_version: str
    preflight_state: str
    manifest_version: str | None
    manifest_path: str | None
    blockers: tuple[PluginPreflightBlockerResponse, ...]

    @classmethod
    def from_projection(
        cls,
        entry: PluginPreflightEntryProjection,
    ) -> PluginPreflightEntryResponse:
        return cls(
            plugin_id=entry.plugin_id,
            name=entry.name,
            lifecycle_state=entry.lifecycle_state,
            lifecycle_version=entry.lifecycle_version,
            preflight_state=entry.preflight_state,
            manifest_version=entry.manifest_version,
            manifest_path=entry.manifest_path,
            blockers=tuple(
                PluginPreflightBlockerResponse.from_projection(blocker)
                for blocker in entry.blockers
            ),
        )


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

    @classmethod
    def from_projection(
        cls,
        projection: PluginPreflightProjection,
    ) -> PluginPreflightResponse:
        return cls(
            app_home=projection.app_home,
            source_roots=projection.source_roots,
            source_discovered_count=projection.source_discovered_count,
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            source_errors=tuple(
                PluginSourceErrorResponse.from_projection(error)
                for error in projection.source_errors
            ),
            source_conflicts=tuple(
                PluginSourceConflictResponse.from_projection(conflict)
                for conflict in projection.source_conflicts
            ),
            lifecycle_record_count=projection.lifecycle_record_count,
            lifecycle_error=projection.lifecycle_error,
            eligible_count=projection.eligible_count,
            blocked_count=projection.blocked_count,
            skipped_count=projection.skipped_count,
            entries=tuple(
                PluginPreflightEntryResponse.from_projection(entry) for entry in projection.entries
            ),
        )
