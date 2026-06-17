from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.plugin_contracts import (
    PluginContractCatalogResult,
    list_plugin_contracts,
)
from branespace.surfaces.http.contracts.plugin_contracts import (
    PluginContractCatalogProjection,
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
        return plugin_contract_catalog_projection_from_result(
            list_plugin_contracts(plugin_source_roots=self._plugin_source_roots)
        )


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
    )
