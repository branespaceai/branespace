from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetDocument,
    AgentRunCompositionPresetRecord,
)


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
