from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    PluginSettingsActionOperationContractReferenceProjection,
    PluginSettingsActionProjection,
    PluginSettingsListProjection,
    PluginSettingsProjection,
    PluginSettingsSchemaCatalogProjection,
    PluginSettingsSchemaProjection,
    PluginSettingsSchemaSourceConflictProjection,
    PluginSettingsSchemaSourceErrorProjection,
)


class PluginSettingsReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: str | None = Field(min_length=1, max_length=255)
    expected_manifest_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")
    settings: dict[str, Any]


class PluginSettingsResponse(BaseModel):
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    revision: str
    settings: dict[str, Any]
    created_at: str
    updated_at: str

    @classmethod
    def from_projection(
        cls,
        projection: PluginSettingsProjection,
    ) -> PluginSettingsResponse:
        return cls(
            plugin_id=projection.plugin_id,
            plugin_version=projection.plugin_version,
            manifest_digest=projection.manifest_digest,
            revision=projection.revision,
            settings=json_object(projection.settings),
            created_at=projection.created_at,
            updated_at=projection.updated_at,
        )


class PluginSettingsListResponse(BaseModel):
    limit: int
    returned_count: int
    snapshots: tuple[PluginSettingsResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: PluginSettingsListProjection,
    ) -> PluginSettingsListResponse:
        return cls(
            limit=projection.limit,
            returned_count=projection.returned_count,
            snapshots=tuple(
                PluginSettingsResponse.from_projection(setting) for setting in projection.snapshots
            ),
        )


def json_object(value: Any) -> dict[str, Any]:
    compatible = to_json_compatible(value)
    if not isinstance(compatible, dict):
        raise ValueError("plugin settings must be a JSON object.")
    return compatible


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


class PluginSettingsActionOperationContractReferenceResponse(BaseModel):
    steward_plugin_id: str
    contract_id: str
    contract_digest: str

    @classmethod
    def from_projection(
        cls,
        reference: PluginSettingsActionOperationContractReferenceProjection,
    ) -> PluginSettingsActionOperationContractReferenceResponse:
        return cls(
            steward_plugin_id=reference.steward_plugin_id,
            contract_id=reference.contract_id,
            contract_digest=reference.contract_digest,
        )


class PluginSettingsActionResponse(BaseModel):
    schema_id: str
    plugin_id: str
    id: str
    label: str
    description: str
    placement: str
    operation_contract_reference: PluginSettingsActionOperationContractReferenceResponse
    host_command_name: str | None

    @classmethod
    def from_projection(
        cls,
        action: PluginSettingsActionProjection,
    ) -> PluginSettingsActionResponse:
        return cls(
            schema_id=action.schema_id,
            plugin_id=action.plugin_id,
            id=action.id,
            label=action.label,
            description=action.description,
            placement=action.placement,
            operation_contract_reference=(
                PluginSettingsActionOperationContractReferenceResponse.from_projection(
                    action.operation_contract_reference
                )
            ),
            host_command_name=action.host_command_name,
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
    settings_action_count: int
    settings_actions: tuple[PluginSettingsActionResponse, ...]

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
            settings_action_count=projection.settings_action_count,
            settings_actions=tuple(
                PluginSettingsActionResponse.from_projection(action)
                for action in projection.settings_actions
            ),
        )
