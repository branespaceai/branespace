from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from branespace.kernel.domain.json_values import to_json_compatible
from branespace.surfaces.http.contracts.plugin_settings_schemas import (
    PluginSettingsSchemaCatalogProjection,
    PluginSettingsSchemaProjection,
    PluginSettingsSchemaSourceConflictProjection,
    PluginSettingsSchemaSourceErrorProjection,
)


class PluginSettingsSchemaSourceErrorResponse(BaseModel):
    manifest_path: str
    message: str

    @classmethod
    def from_projection(
        cls,
        error: PluginSettingsSchemaSourceErrorProjection,
    ) -> PluginSettingsSchemaSourceErrorResponse:
        return cls(manifest_path=error.manifest_path, message=error.message)


class PluginSettingsSchemaSourceConflictResponse(BaseModel):
    canonical_id: str
    manifest_paths: tuple[str, ...]

    @classmethod
    def from_projection(
        cls,
        conflict: PluginSettingsSchemaSourceConflictProjection,
    ) -> PluginSettingsSchemaSourceConflictResponse:
        return cls(canonical_id=conflict.canonical_id, manifest_paths=conflict.manifest_paths)


class PluginSettingsSchemaResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    plugin_id: str
    settings_schema: Any = Field(alias="schema")

    @classmethod
    def from_projection(
        cls,
        schema: PluginSettingsSchemaProjection,
    ) -> PluginSettingsSchemaResponse:
        return cls(
            plugin_id=schema.plugin_id,
            settings_schema=to_json_compatible(schema.schema),
        )


class PluginSettingsSchemaCatalogResponse(BaseModel):
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSettingsSchemaSourceErrorResponse, ...]
    source_conflicts: tuple[PluginSettingsSchemaSourceConflictResponse, ...]
    declared_count: int
    schemas: tuple[PluginSettingsSchemaResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: PluginSettingsSchemaCatalogProjection,
    ) -> PluginSettingsSchemaCatalogResponse:
        return cls(
            source_roots=projection.source_roots,
            source_discovered_count=projection.source_discovered_count,
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            source_errors=tuple(
                PluginSettingsSchemaSourceErrorResponse.from_projection(error)
                for error in projection.source_errors
            ),
            source_conflicts=tuple(
                PluginSettingsSchemaSourceConflictResponse.from_projection(conflict)
                for conflict in projection.source_conflicts
            ),
            declared_count=projection.declared_count,
            schemas=tuple(
                PluginSettingsSchemaResponse.from_projection(schema)
                for schema in projection.schemas
            ),
        )
