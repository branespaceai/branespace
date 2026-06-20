from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.plugins import (
    PluginListResult,
    list_plugins,
)
from branespace.surfaces.http.contracts.plugins import (
    PluginListEntryProjection,
    PluginListProjection,
    PluginSourceConflictProjection,
    PluginSourceErrorProjection,
)


class AppPluginListReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loaded_plugin_ids: Iterable[str] = (),
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loaded_plugin_ids = tuple(runtime_loaded_plugin_ids)

    def list_plugins(self) -> PluginListProjection:
        return plugin_list_projection_from_result(
            list_plugins(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loaded_plugin_ids=self._runtime_loaded_plugin_ids,
            )
        )


def plugin_list_projection_from_result(
    result: PluginListResult,
) -> PluginListProjection:
    return PluginListProjection(
        app_home=str(result.app_home),
        source_roots=tuple(str(root) for root in result.source_roots),
        source_discovered_count=result.source_discovered_count,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        source_errors=tuple(
            PluginSourceErrorProjection(
                manifest_path=error.manifest_path,
                message=error.message,
            )
            for error in result.source_errors
        ),
        source_conflicts=tuple(
            PluginSourceConflictProjection(
                canonical_id=conflict.canonical_id,
                manifest_paths=conflict.manifest_paths,
            )
            for conflict in result.source_conflicts
        ),
        lifecycle_record_count=result.lifecycle_record_count,
        lifecycle_error=result.lifecycle_error,
        activation_error=result.activation_error,
        entries=tuple(
            PluginListEntryProjection(
                plugin_id=entry.plugin_id,
                name=entry.name,
                version=entry.version,
                source_discovered=entry.source_discovered,
                manifest_path=entry.manifest_path,
                installed=entry.installed,
                lifecycle_state=entry.lifecycle_state,
                enabled=entry.enabled,
                activated=entry.activated,
                runtime_loaded=entry.runtime_loaded,
            )
            for entry in result.entries
        ),
    )
