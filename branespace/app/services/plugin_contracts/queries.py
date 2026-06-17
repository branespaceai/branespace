from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.kernel.services.plugins.contract_catalog import (
    DeclaredPluginContract,
    DeclaredPluginContractCatalog,
    PluginContractKind,
)
from branespace.kernel.services.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
)

from .dtos import (
    PluginContractCatalogResult,
    PluginContractDeclarationResult,
    PluginContractSourceConflictResult,
    PluginContractSourceErrorResult,
)


def list_plugin_contracts(
    *,
    plugin_source_roots: Iterable[Path],
) -> PluginContractCatalogResult:
    source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    catalog = DeclaredPluginContractCatalog.from_manifests(
        record.manifest for record in discovery.records
    )
    declarations = tuple(sorted(catalog.declarations(), key=contract_declaration_sort_key))

    return PluginContractCatalogResult(
        source_roots=source_roots,
        source_discovered_count=len(discovery.records),
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        source_errors=source_error_results(discovery.errors),
        source_conflicts=source_conflict_results(discovery.conflicts),
        declared_count=len(declarations),
        brane_type_count=catalog.count_for_kind(PluginContractKind.BRANE_TYPE),
        relation_type_count=catalog.count_for_kind(PluginContractKind.RELATION_TYPE),
        event_type_count=catalog.count_for_kind(PluginContractKind.EVENT_TYPE),
        projection_count=catalog.count_for_kind(PluginContractKind.PROJECTION),
        stream_count=catalog.count_for_kind(PluginContractKind.STREAM),
        declarations=tuple(plugin_contract_declaration_result(item) for item in declarations),
    )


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
