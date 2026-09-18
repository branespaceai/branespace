from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.services.extensions.plugins.settings_schema_catalog import (
    DeclaredPluginSettingsAction,
    DeclaredPluginSettingsSchema,
    DeclaredPluginSettingsSchemaCatalog,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
)

from .dtos import (
    PluginSettingsActionOperationContractReferenceResult,
    PluginSettingsActionResult,
    PluginSettingsSchemaCatalogResult,
    PluginSettingsSchemaResult,
    PluginSettingsSchemaSourceConflictResult,
    PluginSettingsSchemaSourceErrorResult,
)


def list_plugin_settings_schemas(
    *,
    plugin_source_roots: Iterable[Path],
) -> PluginSettingsSchemaCatalogResult:
    source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests(
        record.manifest for record in discovery.records
    )

    return PluginSettingsSchemaCatalogResult(
        source_roots=source_roots,
        source_discovered_count=len(discovery.records),
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        source_errors=source_error_results(discovery.errors),
        source_conflicts=source_conflict_results(discovery.conflicts),
        declared_count=catalog.count(),
        schemas=tuple(plugin_settings_schema_result(schema) for schema in catalog.schemas()),
        settings_action_count=catalog.action_count(),
        settings_actions=tuple(
            plugin_settings_action_result(action) for action in catalog.actions()
        ),
    )


def plugin_settings_schema_result(
    schema: DeclaredPluginSettingsSchema,
) -> PluginSettingsSchemaResult:
    return PluginSettingsSchemaResult(
        plugin_id=schema.plugin_id,
        schema=schema.schema,
    )


def plugin_settings_action_result(
    action: DeclaredPluginSettingsAction,
) -> PluginSettingsActionResult:
    return PluginSettingsActionResult(
        schema_id=action.schema_id,
        plugin_id=action.plugin_id,
        id=action.id,
        label=action.label,
        description=action.description,
        placement=action.placement,
        operation_contract_reference=PluginSettingsActionOperationContractReferenceResult(
            steward_plugin_id=action.steward_plugin_id,
            contract_id=action.contract_id,
            contract_digest=action.contract_digest,
        ),
        host_command_name=action.host_command_name,
    )


def source_error_results(
    errors: Iterable[SourceManifestError],
) -> tuple[PluginSettingsSchemaSourceErrorResult, ...]:
    return tuple(
        PluginSettingsSchemaSourceErrorResult(
            manifest_path=error.manifest_path,
            message=error.message,
        )
        for error in errors
    )


def source_conflict_results(
    conflicts: Iterable[SourceManifestConflict],
) -> tuple[PluginSettingsSchemaSourceConflictResult, ...]:
    return tuple(
        PluginSettingsSchemaSourceConflictResult(
            canonical_id=conflict.canonical_id,
            manifest_paths=conflict.manifest_paths,
        )
        for conflict in conflicts
    )
