from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.capabilities import (
    CapabilityCatalogProjection,
    CapabilityDeclarationProjection,
    CapabilitySourceConflictProjection,
    CapabilitySourceErrorProjection,
)


class CapabilitySourceErrorResponse(BaseModel):
    manifest_path: str
    message: str

    @classmethod
    def from_projection(
        cls,
        error: CapabilitySourceErrorProjection,
    ) -> CapabilitySourceErrorResponse:
        return cls(manifest_path=error.manifest_path, message=error.message)


class CapabilitySourceConflictResponse(BaseModel):
    canonical_id: str
    manifest_paths: tuple[str, ...]

    @classmethod
    def from_projection(
        cls,
        conflict: CapabilitySourceConflictProjection,
    ) -> CapabilitySourceConflictResponse:
        return cls(canonical_id=conflict.canonical_id, manifest_paths=conflict.manifest_paths)


class CapabilityDeclarationResponse(BaseModel):
    capability_name: str
    plugin_id: str
    direction: str
    risk_class: str | None

    @classmethod
    def from_projection(
        cls,
        declaration: CapabilityDeclarationProjection,
    ) -> CapabilityDeclarationResponse:
        return cls(
            capability_name=declaration.capability_name,
            plugin_id=declaration.plugin_id,
            direction=declaration.direction,
            risk_class=declaration.risk_class,
        )


class CapabilityCatalogResponse(BaseModel):
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[CapabilitySourceErrorResponse, ...]
    source_conflicts: tuple[CapabilitySourceConflictResponse, ...]
    declared_count: int
    provided_count: int
    required_count: int
    active_provider_count: int
    declarations: tuple[CapabilityDeclarationResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityCatalogProjection,
    ) -> CapabilityCatalogResponse:
        return cls(
            source_roots=projection.source_roots,
            source_discovered_count=projection.source_discovered_count,
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            source_errors=tuple(
                CapabilitySourceErrorResponse.from_projection(error)
                for error in projection.source_errors
            ),
            source_conflicts=tuple(
                CapabilitySourceConflictResponse.from_projection(conflict)
                for conflict in projection.source_conflicts
            ),
            declared_count=projection.declared_count,
            provided_count=projection.provided_count,
            required_count=projection.required_count,
            active_provider_count=projection.active_provider_count,
            declarations=tuple(
                CapabilityDeclarationResponse.from_projection(declaration)
                for declaration in projection.declarations
            ),
        )
