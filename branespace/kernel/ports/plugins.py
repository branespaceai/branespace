from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
)


class PluginLifecycleStore(Protocol):
    def install(
        self,
        *,
        plugin_id: str,
        name: str,
        version: str,
        source_root: str,
        manifest_path: str,
    ) -> PluginLifecycleRecord: ...

    def get(self, plugin_id: str) -> PluginLifecycleRecord | None: ...

    def replace_release(
        self,
        *,
        plugin_id: str,
        name: str,
        version: str,
        source_root: str,
        manifest_path: str,
    ) -> PluginLifecycleRecord: ...

    def update_state(
        self,
        *,
        plugin_id: str,
        state: PluginLifecycleState,
    ) -> PluginLifecycleRecord: ...

    def list_records(self) -> tuple[PluginLifecycleRecord, ...]: ...
