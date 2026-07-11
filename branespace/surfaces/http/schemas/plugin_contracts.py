from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.plugin_contracts import (
    CapabilityContractDiagnosticProjection,
    CapabilityContractPackageProjection,
    CapabilityContractReferenceProjection,
    PluginContractCatalogProjection,
    PluginContractDeclarationProjection,
    PluginContractSourceConflictProjection,
    PluginContractSourceErrorProjection,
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
