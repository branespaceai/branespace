from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetAnyDocument,
    SequentialAgentRunCompositionPresetRecord,
)


class SequentialAgentRunCompositionPresetStore(Protocol):
    def create(
        self,
        *,
        preset_id: str,
        document: SequentialAgentRunCompositionPresetAnyDocument,
        revision: str,
        timestamp: str,
    ) -> SequentialAgentRunCompositionPresetRecord: ...

    def replace(
        self,
        *,
        preset_id: str,
        document: SequentialAgentRunCompositionPresetAnyDocument,
        revision: str,
        timestamp: str,
    ) -> SequentialAgentRunCompositionPresetRecord: ...

    def replace_family(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        document: SequentialAgentRunCompositionPresetAnyDocument,
        revision: str,
        timestamp: str,
    ) -> SequentialAgentRunCompositionPresetRecord: ...

    def mark_deleted(
        self,
        *,
        preset_id: str,
        revision: str,
        timestamp: str,
    ) -> SequentialAgentRunCompositionPresetRecord: ...

    def get(self, preset_id: str) -> SequentialAgentRunCompositionPresetRecord | None: ...

    def list_records(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
        include_deleted: bool,
    ) -> tuple[SequentialAgentRunCompositionPresetRecord, ...]: ...

    def set_default(
        self,
        *,
        preset_id: str,
        preset_revision: str,
        timestamp: str,
    ) -> AgentRunCompositionPresetDefault: ...

    def get_default(self) -> AgentRunCompositionPresetDefault | None: ...

    def clear_default(self) -> None: ...


class SequentialAgentRunCompositionPresetRevisionUse(Protocol):
    """Read whether an exact preset revision is retained by active work."""

    def has_nonterminal_for_preset_revision(
        self,
        *,
        preset_id: str,
        preset_revision: str,
    ) -> bool: ...
