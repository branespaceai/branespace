from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
)
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission


@dataclass(frozen=True, slots=True)
class PluginActivationCurrentFacts:
    """One installed lifecycle record and its exact latest activation outcome."""

    lifecycle: PluginLifecycleRecord
    activation_event: Event | None


@dataclass(frozen=True, slots=True)
class PluginRuntimeCatalogFacts:
    """Complete installed activation inventory and its one closed native cut."""

    history: CoreHistoryAdmission
    cursor: ProfilePreparationChangeCursor
    activations: tuple[PluginActivationCurrentFacts, ...]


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

    def remove(self, plugin_id: str) -> None: ...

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

    def current_activation_facts(
        self, *, plugin_ids: tuple[str, ...] | None = None
    ) -> tuple[PluginActivationCurrentFacts, ...]:
        """Read current facts in the caller's coherent scope, without history replay.

        None selects the installed inventory; an explicit tuple selects only those
        exact identities. Uninstalled identities have no row. An incomplete or
        inconsistent projection raises rather than implying inactive state.
        """
        ...


class PluginLifecycleActivityReader(Protocol):
    """Conservative Core-wide durable turn fence; never a claim or recovery API."""

    def has_pending_agent_activity(self) -> bool: ...
