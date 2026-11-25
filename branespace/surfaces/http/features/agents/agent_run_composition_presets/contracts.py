from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class AgentRunCompositionPresetEndpointError(RuntimeError):
    pass


class AgentRunCompositionPresetEndpointConflict(AgentRunCompositionPresetEndpointError):
    pass


class AgentRunCompositionPresetEndpointNotFound(AgentRunCompositionPresetEndpointError):
    pass


class AgentRunCompositionPresetEndpointRejected(AgentRunCompositionPresetEndpointError):
    pass


class AgentRunCompositionPresetEndpointUnavailable(AgentRunCompositionPresetEndpointError):
    pass


class AgentRunCompositionPresetEndpointOutcomeUnknown(AgentRunCompositionPresetEndpointUnavailable):
    pass


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetProjection:
    family: str
    execution_profile: str
    preset_id: str
    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    compaction_provider_id: str | None = field(default=None, kw_only=True)
    compaction_provider_plugin_id: str | None = field(default=None, kw_only=True)
    revision: str
    status: str
    created_at: str
    updated_at: str
    deleted_at: str | None
    availability: str
    availability_reason: str | None
    supports_image_input: bool | None = field(default=None, kw_only=True)


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetDefaultProjection:
    preset_id: str
    preset_revision: str
    set_at: str


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetMutationProjection:
    preset: AgentRunCompositionPresetProjection
    changed: bool


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetDefaultMutationProjection:
    default: AgentRunCompositionPresetDefaultProjection | None
    changed: bool


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetListProjection:
    family: str
    execution_profile: str
    limit: int
    returned_count: int
    next_after_preset_id: str | None
    default: AgentRunCompositionPresetDefaultProjection | None
    presets: tuple[AgentRunCompositionPresetProjection, ...]


class AgentRunCompositionPresetEndpoint(Protocol):
    def get_reasoning_effort(self, family: str, profile_id: str, revision: str) -> str | None: ...

    def set_reasoning_effort(
        self, family: str, profile_id: str, revision: str, expected: str | None, effort: str | None
    ) -> str | None: ...

    def list_presets(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
    ) -> AgentRunCompositionPresetListProjection: ...

    def get_preset(self, *, preset_id: str) -> AgentRunCompositionPresetProjection: ...

    def create_preset(
        self,
        *,
        display_name: str,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        model_provider_id: str,
        model_provider_plugin_id: str,
        model_id: str,
        compaction_provider_id: str | None = None,
        compaction_provider_plugin_id: str | None = None,
    ) -> AgentRunCompositionPresetMutationProjection: ...

    def replace_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        display_name: str,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        model_provider_id: str,
        model_provider_plugin_id: str,
        model_id: str,
        compaction_provider_id: str | None = None,
        compaction_provider_plugin_id: str | None = None,
    ) -> AgentRunCompositionPresetMutationProjection: ...

    def delete_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> AgentRunCompositionPresetMutationProjection: ...

    def set_default(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> AgentRunCompositionPresetDefaultMutationProjection: ...

    def clear_default(
        self,
        *,
        expected_preset_id: str | None,
        expected_preset_revision: str | None,
    ) -> AgentRunCompositionPresetDefaultMutationProjection: ...
