from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.capabilities import (
    CapabilityCatalogResult,
    list_capabilities,
)
from branespace.surfaces.http.contracts.capabilities import (
    CapabilityCatalogProjection,
    CapabilityDeclarationProjection,
    CapabilitySourceConflictProjection,
    CapabilitySourceErrorProjection,
)


class AppCapabilityCatalogReader:
    def __init__(
        self,
        *,
        plugin_source_roots: Iterable[str | Path],
    ) -> None:
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def list_capabilities(self) -> CapabilityCatalogProjection:
        return capability_catalog_projection_from_result(
            list_capabilities(plugin_source_roots=self._plugin_source_roots)
        )


def capability_catalog_projection_from_result(
    result: CapabilityCatalogResult,
) -> CapabilityCatalogProjection:
    return CapabilityCatalogProjection(
        source_roots=tuple(str(root) for root in result.source_roots),
        source_discovered_count=result.source_discovered_count,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        source_errors=tuple(
            CapabilitySourceErrorProjection(
                manifest_path=error.manifest_path,
                message=error.message,
            )
            for error in result.source_errors
        ),
        source_conflicts=tuple(
            CapabilitySourceConflictProjection(
                canonical_id=conflict.canonical_id,
                manifest_paths=conflict.manifest_paths,
            )
            for conflict in result.source_conflicts
        ),
        declared_count=result.declared_count,
        provided_count=result.provided_count,
        required_count=result.required_count,
        active_provider_count=result.active_provider_count,
        declarations=tuple(
            CapabilityDeclarationProjection(
                capability_name=declaration.capability_name,
                plugin_id=declaration.plugin_id,
                direction=declaration.direction,
                risk_class=declaration.risk_class,
            )
            for declaration in result.declarations
        ),
    )
