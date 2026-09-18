from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    CapabilityContractCatalogDiagnostic,
    CapabilityContractCatalogLimitError,
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
    DeclaredCapabilityContractReference,
)
from branespace.kernel.services.extensions.plugins.contract_catalog import (
    DeclaredPluginContract,
    DeclaredPluginContractCatalog,
    PluginContractKind,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
    SourcePluginRecord,
)

from .dtos import (
    CapabilityContractDiagnosticResult,
    CapabilityContractPackageResult,
    CapabilityContractReferenceResult,
    PluginContractCatalogResult,
    PluginContractDeclarationResult,
    PluginContractSourceConflictResult,
    PluginContractSourceErrorResult,
)

MAX_PLUGIN_CONTRACT_PROJECTED_RECORDS = 4_096
PLUGIN_CONTRACT_PROJECTION_LIMIT_MESSAGE = (
    "plugin contract source inspection exceeds its 4096-record projection limit."
)


class PluginContractProjectionLimitExceeded(ValueError):
    """Raised when a complete source-inspection projection cannot fit its budget."""


def list_plugin_contracts(
    *,
    plugin_source_roots: Iterable[Path],
) -> PluginContractCatalogResult:
    source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    declaration_count, package_count, reference_count = source_projection_record_counts(
        discovery.records,
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
    )
    fixed_projection_count = len(discovery.errors) + len(discovery.conflicts) + declaration_count
    named_catalog = DeclaredPluginContractCatalog.from_manifests(
        record.manifest for record in discovery.records
    )
    declarations = named_catalog.declarations()
    try:
        capability_contract_catalog = DeclaredCapabilityContractCatalog.from_source_records(
            discovery.records,
            maximum_records=MAX_PLUGIN_CONTRACT_PROJECTED_RECORDS - fixed_projection_count,
        )
    except CapabilityContractCatalogLimitError as exc:
        raise PluginContractProjectionLimitExceeded(
            PLUGIN_CONTRACT_PROJECTION_LIMIT_MESSAGE
        ) from exc

    declarations = tuple(sorted(declarations, key=contract_declaration_sort_key))

    return PluginContractCatalogResult(
        source_roots=source_roots,
        source_discovered_count=len(discovery.records),
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        source_errors=source_error_results(discovery.errors),
        source_conflicts=source_conflict_results(discovery.conflicts),
        declared_count=len(declarations),
        brane_type_count=named_catalog.count_for_kind(PluginContractKind.BRANE_TYPE),
        relation_type_count=named_catalog.count_for_kind(PluginContractKind.RELATION_TYPE),
        event_type_count=named_catalog.count_for_kind(PluginContractKind.EVENT_TYPE),
        projection_count=named_catalog.count_for_kind(PluginContractKind.PROJECTION),
        stream_count=named_catalog.count_for_kind(PluginContractKind.STREAM),
        declarations=tuple(plugin_contract_declaration_result(item) for item in declarations),
        capability_contract_package_count=capability_contract_catalog.package_count(),
        capability_contract_packages=tuple(
            capability_contract_package_result(package)
            for package in capability_contract_catalog.packages()
        ),
        capability_contract_reference_count=capability_contract_catalog.reference_count(),
        capability_contract_references=tuple(
            capability_contract_reference_result(reference)
            for reference in capability_contract_catalog.references()
        ),
        capability_contract_diagnostic_count=capability_contract_catalog.diagnostic_count(),
        capability_contract_diagnostics=tuple(
            capability_contract_diagnostic_result(diagnostic)
            for diagnostic in capability_contract_catalog.diagnostics()
        ),
        capability_contract_catalog_structurally_valid=(
            capability_contract_catalog.structurally_valid()
        ),
        capability_contract_all_references_resolved=(
            capability_contract_catalog.all_references_resolved()
        ),
    )


def enforce_projection_record_limit(
    *,
    source_error_count: int,
    source_conflict_count: int,
    declaration_count: int,
    capability_contract_package_count: int,
    capability_contract_reference_count: int,
    capability_contract_diagnostic_count: int,
) -> None:
    projected_record_count = sum(
        (
            source_error_count,
            source_conflict_count,
            declaration_count,
            capability_contract_package_count,
            capability_contract_reference_count,
            capability_contract_diagnostic_count,
        )
    )
    require_projection_record_count_within_limit(projected_record_count)


def source_projection_record_counts(
    records: Iterable[SourcePluginRecord],
    *,
    source_error_count: int,
    source_conflict_count: int,
) -> tuple[int, int, int]:
    declaration_count = 0
    package_count = 0
    reference_count = 0
    projected_count = source_error_count + source_conflict_count
    require_projection_record_count_within_limit(projected_count)

    for record in records:
        manifest = record.manifest
        named_count = sum(
            len(values)
            for values in (
                manifest.brane_types,
                manifest.relation_types,
                manifest.event_types,
                manifest.projections,
                manifest.streams,
            )
        )
        declaration_count += named_count
        projected_count += named_count
        require_projection_record_count_within_limit(projected_count)

        record_package_count = len(manifest.capabilities.contracts)
        package_count += record_package_count
        projected_count += record_package_count
        require_projection_record_count_within_limit(projected_count)

        for provided in manifest.capabilities.provides:
            provided_reference_count = len(provided.contract_references)
            reference_count += provided_reference_count
            projected_count += provided_reference_count
            require_projection_record_count_within_limit(projected_count)
        for requirement in manifest.capabilities.contract_requirements:
            required_reference_count = len(requirement.accepts)
            reference_count += required_reference_count
            projected_count += required_reference_count
            require_projection_record_count_within_limit(projected_count)
    return declaration_count, package_count, reference_count


def require_projection_record_count_within_limit(projected_count: int) -> None:
    if projected_count > MAX_PLUGIN_CONTRACT_PROJECTED_RECORDS:
        raise PluginContractProjectionLimitExceeded(PLUGIN_CONTRACT_PROJECTION_LIMIT_MESSAGE)


def contract_declaration_sort_key(
    declaration: DeclaredPluginContract,
) -> tuple[str, str, str]:
    return (
        declaration.kind.value,
        declaration.contract_name,
        declaration.plugin_id,
    )


def plugin_contract_declaration_result(
    declaration: DeclaredPluginContract,
) -> PluginContractDeclarationResult:
    return PluginContractDeclarationResult(
        kind=declaration.kind.value,
        contract_name=declaration.contract_name,
        plugin_id=declaration.plugin_id,
    )


def capability_contract_package_result(
    package: DeclaredCapabilityContractPackage,
) -> CapabilityContractPackageResult:
    return CapabilityContractPackageResult(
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


def capability_contract_reference_result(
    reference: DeclaredCapabilityContractReference,
) -> CapabilityContractReferenceResult:
    return CapabilityContractReferenceResult(
        source_root=reference.source_root,
        manifest_path=reference.manifest_path,
        declaring_plugin_id=reference.declaring_plugin_id,
        direction=reference.direction.value,
        capability_name=reference.capability_name,
        declared_steward_plugin_id=reference.declared_steward_plugin_id,
        contract_id=reference.contract_id,
        declared_contract_digest=reference.declared_contract_digest,
        available_contract_digest=reference.available_contract_digest,
        reference_resolved=reference.reference_resolved,
        failure_codes=reference.failure_codes,
    )


def capability_contract_diagnostic_result(
    diagnostic: CapabilityContractCatalogDiagnostic,
) -> CapabilityContractDiagnosticResult:
    return CapabilityContractDiagnosticResult(
        code=diagnostic.code,
        declared_steward_plugin_id=diagnostic.declared_steward_plugin_id,
        component_role=diagnostic.component_role,
        component_id=diagnostic.component_id,
        affected_contract_ids=diagnostic.affected_contract_ids,
        detail=diagnostic.detail,
    )


def source_error_results(
    errors: Iterable[SourceManifestError],
) -> tuple[PluginContractSourceErrorResult, ...]:
    return tuple(
        PluginContractSourceErrorResult(
            manifest_path=error.manifest_path,
            message=error.message,
        )
        for error in errors
    )


def source_conflict_results(
    conflicts: Iterable[SourceManifestConflict],
) -> tuple[PluginContractSourceConflictResult, ...]:
    return tuple(
        PluginContractSourceConflictResult(
            canonical_id=conflict.canonical_id,
            manifest_paths=conflict.manifest_paths,
        )
        for conflict in conflicts
    )
