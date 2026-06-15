from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.plugins import (
    PluginPreflightResult,
    preflight_plugins,
)
from branespace.surfaces.http.contracts.plugins import (
    PluginPreflightBlockerProjection,
    PluginPreflightEntryProjection,
    PluginPreflightProjection,
    PluginSourceConflictProjection,
    PluginSourceErrorProjection,
)


class AppPluginPreflightReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def preflight(self) -> PluginPreflightProjection:
        return plugin_preflight_projection_from_result(
            preflight_plugins(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
            )
        )


def plugin_preflight_projection_from_result(
    result: PluginPreflightResult,
) -> PluginPreflightProjection:
    return PluginPreflightProjection(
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
        eligible_count=result.eligible_count,
        blocked_count=result.blocked_count,
        skipped_count=result.skipped_count,
        entries=tuple(
            PluginPreflightEntryProjection(
                plugin_id=entry.plugin_id,
                name=entry.name,
                lifecycle_state=entry.lifecycle_state,
                lifecycle_version=entry.lifecycle_version,
                preflight_state=entry.preflight_state,
                manifest_version=entry.manifest_version,
                manifest_path=entry.manifest_path,
                blockers=tuple(
                    PluginPreflightBlockerProjection(
                        code=blocker.code,
                        detail=blocker.detail,
                    )
                    for blocker in entry.blockers
                ),
            )
            for entry in result.entries
        ),
    )
