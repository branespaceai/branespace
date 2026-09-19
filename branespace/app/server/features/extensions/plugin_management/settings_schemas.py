from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.management.settings_schemas import (
    PluginSettingsSchemaCatalogResult,
    list_plugin_settings_schemas,
)
from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    PluginSettingsActionOperationContractReferenceProjection,
    PluginSettingsActionProjection,
    PluginSettingsSchemaCatalogProjection,
    PluginSettingsSchemaProjection,
    PluginSettingsSchemaSourceConflictProjection,
    PluginSettingsSchemaSourceErrorProjection,
)


class AppPluginSettingsSchemaCatalogReader:
    def __init__(
        self,
        *,
        plugin_source_roots: Iterable[str | Path],
    ) -> None:
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def list_plugin_settings_schemas(self) -> PluginSettingsSchemaCatalogProjection:
        return plugin_settings_schema_catalog_projection_from_result(
            list_plugin_settings_schemas(plugin_source_roots=self._plugin_source_roots)
        )


def plugin_settings_schema_catalog_projection_from_result(
    result: PluginSettingsSchemaCatalogResult,
) -> PluginSettingsSchemaCatalogProjection:
    return PluginSettingsSchemaCatalogProjection(
        source_roots=tuple(str(root) for root in result.source_roots),
        source_discovered_count=result.source_discovered_count,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        source_errors=tuple(
            PluginSettingsSchemaSourceErrorProjection(
                manifest_path=error.manifest_path,
                message=error.message,
            )
            for error in result.source_errors
        ),
        source_conflicts=tuple(
            PluginSettingsSchemaSourceConflictProjection(
                canonical_id=conflict.canonical_id,
                manifest_paths=conflict.manifest_paths,
            )
            for conflict in result.source_conflicts
        ),
        declared_count=result.declared_count,
        schemas=tuple(
            PluginSettingsSchemaProjection(
                plugin_id=schema.plugin_id,
                schema=schema.schema,
            )
            for schema in result.schemas
        ),
        settings_action_count=result.settings_action_count,
        settings_actions=tuple(
            PluginSettingsActionProjection(
                schema_id=action.schema_id,
                plugin_id=action.plugin_id,
                id=action.id,
                label=action.label,
                description=action.description,
                placement=action.placement,
                operation_contract_reference=(
                    PluginSettingsActionOperationContractReferenceProjection(
                        steward_plugin_id=(action.operation_contract_reference.steward_plugin_id),
                        contract_id=action.operation_contract_reference.contract_id,
                        contract_digest=action.operation_contract_reference.contract_digest,
                    )
                ),
                host_command_name=action.host_command_name,
            )
            for action in result.settings_actions
        ),
    )
