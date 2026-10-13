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

    def list_records(self, *, limit: int | None = None) -> tuple[PluginLifecycleRecord, ...]: ...


class PluginLifecycleActivityReader(Protocol):
    """Conservative Core-wide durable turn fence; never a claim or recovery API."""

    def has_pending_agent_activity(self) -> bool: ...
