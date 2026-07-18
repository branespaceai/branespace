from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


class PluginSettingsServiceRejected(RuntimeError):
    """Base class for a bounded plugin-settings surface rejection."""


class PluginSettingsNotFound(PluginSettingsServiceRejected):
    """Raised when the requested plugin has no stored settings document."""


class PluginSettingsRevisionConflict(PluginSettingsServiceRejected):
    """Raised when a replacement names a revision that is no longer current."""


class PluginSettingsValidationRejected(PluginSettingsServiceRejected):
    """Raised when a replacement fails typed settings admission."""


class PluginSettingsUnavailable(PluginSettingsServiceRejected):
    """Raised when the settings service cannot safely answer the request."""


@dataclass(frozen=True)
class PluginSettingsProjection:
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    revision: str
    settings: Mapping[str, Any]
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class PluginSettingsListProjection:
    limit: int
    returned_count: int
    snapshots: tuple[PluginSettingsProjection, ...]


class PluginSettingsEndpoint(Protocol):
    def list_plugin_settings(self, *, limit: int) -> PluginSettingsListProjection: ...

    def get_plugin_settings(self, *, plugin_id: str) -> PluginSettingsProjection: ...

    def replace_plugin_settings(
        self,
        *,
        plugin_id: str,
        expected_revision: str | None,
        settings: Mapping[str, Any],
    ) -> PluginSettingsProjection: ...
