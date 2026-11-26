from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetDocument,
    AgentRunCompositionPresetRecord,
)
from branespace.kernel.domain.substrate.events import Event


class AgentRunCompositionPresetStore(Protocol):
    def create(
        self,
        *,
        preset_id: str,
        document: AgentRunCompositionPresetDocument,
        revision: str,
        timestamp: str,
    ) -> AgentRunCompositionPresetRecord: ...

    def replace(
        self,
        *,
        preset_id: str,
        document: AgentRunCompositionPresetDocument,
        revision: str,
        timestamp: str,
    ) -> AgentRunCompositionPresetRecord: ...

    def mark_deleted(
        self,
        *,
        preset_id: str,
        revision: str,
        timestamp: str,
    ) -> AgentRunCompositionPresetRecord: ...

    def get(self, preset_id: str) -> AgentRunCompositionPresetRecord | None: ...

    def latest_event(self, preset_id: str) -> Event | None: ...

    def get_with_latest_event(
        self, preset_id: str
    ) -> tuple[AgentRunCompositionPresetRecord | None, Event | None]:
        return self.get(preset_id), self.latest_event(preset_id)

    def list_latest_events(self, *, limit: int, after_preset_id: str | None) -> tuple[Event, ...]:
        """Canonical heads, including deleted presets; pagination is by preset ID."""
        ...

    def list_records(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
        include_deleted: bool,
    ) -> tuple[AgentRunCompositionPresetRecord, ...]: ...

    def set_default(
        self,
        *,
        preset_id: str,
        preset_revision: str,
        timestamp: str,
    ) -> AgentRunCompositionPresetDefault: ...

    def get_default(self) -> AgentRunCompositionPresetDefault | None: ...

    def clear_default(self) -> None: ...


def read_preset_with_event(store: AgentRunCompositionPresetStore, preset_id: str):
    acquire = getattr(store, "get_with_latest_event", None)
    if callable(acquire):
        return acquire(preset_id)
    return store.get(preset_id), store.latest_event(preset_id)
