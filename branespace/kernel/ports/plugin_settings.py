from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.events import Event
from branespace.kernel.domain.plugin_settings import (
    PluginSettingsSchemaArtifact,
    PluginSettingsSnapshot,
)
from branespace.kernel.domain.plugins import PluginLifecycleRecord


class PluginSettingsSchemaCurrentReader(Protocol):
    """Resolve the exact settings schema visible in the active transaction."""

    def __call__(self) -> PluginSettingsSchemaArtifact | None: ...


class PluginSettingsSchemaActivationResolver(Protocol):
    """Resolve a source schema against one coherent lifecycle/event snapshot."""

    def __call__(
        self,
        *,
        lifecycle_records: tuple[PluginLifecycleRecord, ...],
        activation_events: tuple[Event, ...],
    ) -> PluginSettingsSchemaArtifact | None: ...


class PluginSettingsStore(Protocol):
    def get(self, *, plugin_id: str) -> PluginSettingsSnapshot | None: ...

    def list(self, *, limit: int) -> tuple[PluginSettingsSnapshot, ...]: ...

    def upsert(
        self,
        *,
        plugin_id: str,
        plugin_version: str,
        manifest_digest: str,
        revision: str,
        settings: Mapping[str, Any],
    ) -> None: ...
