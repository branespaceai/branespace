from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.plugin_runtime import PluginRuntimeLoadingResult
from branespace.app.services.plugin_settings import (
    PluginSettingsCommandValidationError,
    PluginSettingsNotFoundError,
    PluginSettingsQueryError,
    PluginSettingsRevisionConflictError,
    PluginSettingsSnapshotResult,
    PluginSettingsUnavailableError,
    get_plugin_settings,
    list_plugin_settings,
    replace_plugin_settings,
)
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.surfaces.http.contracts.plugin_settings import (
    PluginSettingsListProjection,
    PluginSettingsNotFound,
    PluginSettingsProjection,
    PluginSettingsRevisionConflict,
    PluginSettingsUnavailable,
    PluginSettingsValidationRejected,
)


class AppPluginSettingsService:
    def __init__(
        self,
        *,
        app_home: Path | None,
        plugin_source_roots: Iterable[str | Path],
        runtime_snapshot: PluginRuntimeLoadingResult,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_snapshot = runtime_snapshot

    def list_plugin_settings(self, *, limit: int) -> PluginSettingsListProjection:
        try:
            result = list_plugin_settings(
                home=self._app_home,
                limit=limit,
            )
        except PluginSettingsQueryError:
            raise PluginSettingsUnavailable from None
        return PluginSettingsListProjection(
            limit=result.limit,
            returned_count=result.returned_count,
            snapshots=tuple(plugin_settings_projection(snapshot) for snapshot in result.snapshots),
        )

    def get_plugin_settings(self, *, plugin_id: str) -> PluginSettingsProjection:
        try:
            result = get_plugin_settings(home=self._app_home, plugin_id=plugin_id)
        except PluginSettingsNotFoundError:
            raise PluginSettingsNotFound from None
        except PluginSettingsQueryError:
            raise PluginSettingsUnavailable from None
        return plugin_settings_projection(result.snapshot)

    def replace_plugin_settings(
        self,
        *,
        plugin_id: str,
        expected_revision: str | None,
        settings: Mapping[str, Any],
    ) -> PluginSettingsProjection:
        try:
            result = replace_plugin_settings(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                plugin_id=plugin_id,
                settings=settings,
                expected_revision=expected_revision,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=None,
                runtime_snapshot=self._runtime_snapshot,
            )
        except PluginSettingsRevisionConflictError:
            raise PluginSettingsRevisionConflict from None
        except PluginSettingsCommandValidationError:
            raise PluginSettingsValidationRejected from None
        except PluginSettingsUnavailableError:
            raise PluginSettingsUnavailable from None
        return plugin_settings_projection(result)


def plugin_settings_projection(
    result: PluginSettingsSnapshotResult,
) -> PluginSettingsProjection:
    return PluginSettingsProjection(
        plugin_id=result.plugin_id,
        plugin_version=result.plugin_version,
        manifest_digest=result.manifest_digest,
        revision=result.revision,
        settings=result.settings,
        created_at=result.created_at,
        updated_at=result.updated_at,
    )
