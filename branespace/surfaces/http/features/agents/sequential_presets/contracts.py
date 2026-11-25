from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class SequentialAgentRunCompositionPresetEndpointError(RuntimeError):
    pass


class SequentialAgentRunCompositionPresetEndpointConflict(
    SequentialAgentRunCompositionPresetEndpointError
):
    pass


class SequentialAgentRunCompositionPresetEndpointConnectionReviewRequired(
    SequentialAgentRunCompositionPresetEndpointConflict
):
    """A selected connection no longer has a current tool list."""


class SequentialAgentRunCompositionPresetEndpointToolsChanged(
    SequentialAgentRunCompositionPresetEndpointConflict
):
    """Current canonical catalog evidence requires review of the saved tools."""


class SequentialAgentRunCompositionPresetEndpointCatalogExpired(
    SequentialAgentRunCompositionPresetEndpointConflict
):
    """An explicit tool-catalog refresh is required before permission review."""


class SequentialAgentRunCompositionPresetEndpointNotFound(
    SequentialAgentRunCompositionPresetEndpointError
):
    pass


class SequentialAgentRunCompositionPresetEndpointRejected(
    SequentialAgentRunCompositionPresetEndpointError
):
    pass


class SequentialAgentRunCompositionPresetEndpointUnavailable(
    SequentialAgentRunCompositionPresetEndpointError
):
    pass


class SequentialAgentRunCompositionPresetEndpointOutcomeUnknown(
    SequentialAgentRunCompositionPresetEndpointUnavailable
):
    pass


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetProjection:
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
    memory_mode: str
    memory_plugin_id: str | None
    memory_recall_provider_id: str | None
    memory_observe_provider_id: str | None
    memory_scope_id: str | None
    computer_resource_reference: str | None
    computer_selection_id: str | None
    revision: str
    status: str
    created_at: str
    updated_at: str
    deleted_at: str | None
    availability: str
    availability_reason: str | None
    supports_image_input: bool | None = field(default=None, kw_only=True)
    image_generation_provider_id: str | None = None
    image_generation_provider_plugin_id: str | None = None
    image_generation_model_id: str | None = None
    web_search_provider_id: str | None = None
    web_search_provider_plugin_id: str | None = None
    web_search_model_id: str | None = None


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetDefaultProjection:
    preset_id: str
    preset_revision: str
    set_at: str


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetMutationProjection:
    preset: SequentialAgentRunCompositionPresetProjection
    changed: bool


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetDefaultMutationProjection:
    default: SequentialAgentRunCompositionPresetDefaultProjection | None
    changed: bool


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetListProjection:
    family: str
    execution_profile: str
    limit: int
    returned_count: int
    next_after_preset_id: str | None
    default: SequentialAgentRunCompositionPresetDefaultProjection | None
    presets: tuple[SequentialAgentRunCompositionPresetProjection, ...]


class SequentialAgentRunCompositionPresetEndpoint(Protocol):
    def list_presets(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
    ) -> SequentialAgentRunCompositionPresetListProjection: ...

    def get_preset(
        self,
        *,
        preset_id: str,
    ) -> SequentialAgentRunCompositionPresetProjection: ...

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
        memory_mode: str,
        memory_plugin_id: str | None,
        memory_recall_provider_id: str | None,
        memory_observe_provider_id: str | None,
        memory_scope_id: str | None,
        computer_resource_reference: str,
        image_generation_provider_id: str | None,
        image_generation_provider_plugin_id: str | None,
        image_generation_model_id: str | None,
        web_search_provider_id: str | None,
        web_search_provider_plugin_id: str | None,
        web_search_model_id: str | None,
    ) -> SequentialAgentRunCompositionPresetMutationProjection: ...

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
        memory_mode: str,
        memory_plugin_id: str | None,
        memory_recall_provider_id: str | None,
        memory_observe_provider_id: str | None,
        memory_scope_id: str | None,
        computer_resource_reference: str,
        image_generation_provider_id: str | None,
        image_generation_provider_plugin_id: str | None,
        image_generation_model_id: str | None,
        web_search_provider_id: str | None,
        web_search_provider_plugin_id: str | None,
        web_search_model_id: str | None,
    ) -> SequentialAgentRunCompositionPresetMutationProjection: ...

    def delete_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> SequentialAgentRunCompositionPresetMutationProjection: ...

    def set_default(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> SequentialAgentRunCompositionPresetDefaultMutationProjection: ...

    def clear_default(
        self,
        *,
        expected_preset_id: str | None,
        expected_preset_revision: str | None,
    ) -> SequentialAgentRunCompositionPresetDefaultMutationProjection: ...
