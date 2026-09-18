from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSchemaArtifact,
    PluginSettingsSnapshot,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleRecord
from branespace.kernel.domain.substrate.events import Event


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
