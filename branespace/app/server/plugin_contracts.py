from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.plugin_contracts import (
    PluginContractCatalogResult,
    PluginContractProjectionLimitExceeded,
    list_plugin_contracts,
)
from branespace.surfaces.http.contracts.plugin_contracts import (
    CapabilityContractDiagnosticProjection,
    CapabilityContractPackageProjection,
    CapabilityContractReferenceProjection,
    PluginContractCatalogProjection,
    PluginContractCatalogProjectionLimitExceeded,
    PluginContractDeclarationProjection,
    PluginContractSourceConflictProjection,
    PluginContractSourceErrorProjection,
)


class AppPluginContractCatalogReader:
    def __init__(
        self,
        *,
        plugin_source_roots: Iterable[str | Path],
    ) -> None:
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def list_plugin_contracts(self) -> PluginContractCatalogProjection:
        try:
            result = list_plugin_contracts(plugin_source_roots=self._plugin_source_roots)
        except PluginContractProjectionLimitExceeded as exc:
            raise PluginContractCatalogProjectionLimitExceeded(str(exc)) from exc
        return plugin_contract_catalog_projection_from_result(result)


def plugin_contract_catalog_projection_from_result(
    result: PluginContractCatalogResult,
) -> PluginContractCatalogProjection:
    return PluginContractCatalogProjection(
        source_roots=tuple(str(root) for root in result.source_roots),
        source_discovered_count=result.source_discovered_count,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        source_errors=tuple(
            PluginContractSourceErrorProjection(
                manifest_path=error.manifest_path,
                message=error.message,
            )
            for error in result.source_errors
        ),
        source_conflicts=tuple(
            PluginContractSourceConflictProjection(
                canonical_id=conflict.canonical_id,
                manifest_paths=conflict.manifest_paths,
            )
            for conflict in result.source_conflicts
        ),
        declared_count=result.declared_count,
        brane_type_count=result.brane_type_count,
        relation_type_count=result.relation_type_count,
        event_type_count=result.event_type_count,
        projection_count=result.projection_count,
        stream_count=result.stream_count,
        declarations=tuple(
            PluginContractDeclarationProjection(
                kind=declaration.kind,
                contract_name=declaration.contract_name,
                plugin_id=declaration.plugin_id,
            )
            for declaration in result.declarations
        ),
        capability_contract_package_count=result.capability_contract_package_count,
        capability_contract_packages=tuple(
            CapabilityContractPackageProjection(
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
            for package in result.capability_contract_packages
        ),
        capability_contract_reference_count=result.capability_contract_reference_count,
        capability_contract_references=tuple(
            CapabilityContractReferenceProjection(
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
            for reference in result.capability_contract_references
        ),
        capability_contract_diagnostic_count=result.capability_contract_diagnostic_count,
        capability_contract_diagnostics=tuple(
            CapabilityContractDiagnosticProjection(
                code=diagnostic.code,
                declared_steward_plugin_id=diagnostic.declared_steward_plugin_id,
                component_role=diagnostic.component_role,
                component_id=diagnostic.component_id,
                affected_contract_ids=diagnostic.affected_contract_ids,
                detail=diagnostic.detail,
            )
            for diagnostic in result.capability_contract_diagnostics
        ),
        capability_contract_catalog_structurally_valid=(
            result.capability_contract_catalog_structurally_valid
        ),
        capability_contract_all_references_resolved=(
            result.capability_contract_all_references_resolved
        ),
    )
