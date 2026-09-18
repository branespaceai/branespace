from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.services.capabilities.catalog import (
    CapabilityCatalog,
    CapabilityDeclaration,
    CapabilityDeclarationDirection,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
)

from .dtos import (
    CapabilityCatalogResult,
    CapabilityDeclarationResult,
    CapabilitySourceConflictResult,
    CapabilitySourceErrorResult,
)


def list_capabilities(
    *,
    plugin_source_roots: Iterable[Path],
) -> CapabilityCatalogResult:
    source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    catalog = CapabilityCatalog.from_manifests(record.manifest for record in discovery.records)
    declarations = tuple(sorted(catalog.declarations(), key=capability_declaration_sort_key))
    provided_count = sum(
        1
        for declaration in declarations
        if declaration.direction is CapabilityDeclarationDirection.PROVIDES
    )
    required_count = sum(
        1
        for declaration in declarations
        if declaration.direction is CapabilityDeclarationDirection.REQUIRES
    )

    return CapabilityCatalogResult(
        source_roots=source_roots,
        source_discovered_count=len(discovery.records),
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        source_errors=source_error_results(discovery.errors),
        source_conflicts=source_conflict_results(discovery.conflicts),
        declared_count=len(declarations),
        provided_count=provided_count,
        required_count=required_count,
        active_provider_count=0,
        declarations=tuple(
            capability_declaration_result(declaration) for declaration in declarations
        ),
    )


def capability_declaration_sort_key(
    declaration: CapabilityDeclaration,
) -> tuple[str, str, str]:
    return (
        declaration.capability_name,
        declaration.direction.value,
        declaration.plugin_id,
    )


def capability_declaration_result(
    declaration: CapabilityDeclaration,
) -> CapabilityDeclarationResult:
    return CapabilityDeclarationResult(
        capability_name=declaration.capability_name,
        plugin_id=declaration.plugin_id,
        direction=declaration.direction.value,
        risk_class=None if declaration.risk_class is None else declaration.risk_class.value,
    )


def source_error_results(
    errors: Iterable[SourceManifestError],
) -> tuple[CapabilitySourceErrorResult, ...]:
    return tuple(
        CapabilitySourceErrorResult(
            manifest_path=error.manifest_path,
            message=error.message,
        )
        for error in errors
    )


def source_conflict_results(
    conflicts: Iterable[SourceManifestConflict],
) -> tuple[CapabilitySourceConflictResult, ...]:
    return tuple(
        CapabilitySourceConflictResult(
            canonical_id=conflict.canonical_id,
            manifest_paths=conflict.manifest_paths,
        )
        for conflict in conflicts
    )
