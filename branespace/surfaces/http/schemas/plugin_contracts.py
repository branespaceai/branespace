from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.plugin_contracts import (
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
        )
