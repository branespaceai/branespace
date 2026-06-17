from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.kernel.services.plugins.settings_schema_catalog import (
    DeclaredPluginSettingsSchema,
    DeclaredPluginSettingsSchemaCatalog,
)
from branespace.kernel.services.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
)

from .dtos import (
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
    )


def plugin_settings_schema_result(
    schema: DeclaredPluginSettingsSchema,
) -> PluginSettingsSchemaResult:
    return PluginSettingsSchemaResult(
        plugin_id=schema.plugin_id,
        schema=schema.schema,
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
