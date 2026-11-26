from __future__ import annotations

from dataclasses import asdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contracts import (
    SequentialAgentRunCompositionPresetDefaultMutationProjection,
    SequentialAgentRunCompositionPresetDefaultProjection,
    SequentialAgentRunCompositionPresetListProjection,
    SequentialAgentRunCompositionPresetMutationProjection,
    SequentialAgentRunCompositionPresetProjection,
)

_PRESET_ID_PATTERN = r"^preset_[0-9a-f]{32}$"
_REVISION_PATTERN = r"^rev_[0-9a-f]{32}$"
_CANONICAL_UUID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
_SHA256_PATTERN = r"^sha256:[0-9a-f]{64}$"


class SequentialAgentRunCompositionPresetDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    display_name: str = Field(min_length=1, max_length=128)
    agent_provider_id: str = Field(min_length=1, max_length=255)
    agent_provider_plugin_id: str = Field(min_length=1, max_length=255)
    model_provider_id: str = Field(min_length=1, max_length=255)
    model_provider_plugin_id: str = Field(min_length=1, max_length=255)
    model_id: str = Field(min_length=1, max_length=255)
    compaction_provider_id: str | None = Field(default=None, min_length=1, max_length=255)
    compaction_provider_plugin_id: str | None = Field(default=None, min_length=1, max_length=255)
    memory_mode: Literal["disabled", "bound"]
    memory_plugin_id: str | None = Field(default=None, min_length=1, max_length=255)
    memory_recall_provider_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )
    memory_observe_provider_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )
    memory_scope_id: str | None = Field(default=None, min_length=1, max_length=255)
    computer_resource_reference: str = Field(pattern=_CANONICAL_UUID_PATTERN)
    image_generation_provider_id: str | None = Field(default=None, min_length=1, max_length=255)
    image_generation_provider_plugin_id: str | None = Field(
        default=None, min_length=1, max_length=255
    )
    image_generation_model_id: str | None = Field(default=None, min_length=1, max_length=255)
    web_search_provider_id: str | None = Field(default=None, min_length=1, max_length=255)
    web_search_provider_plugin_id: str | None = Field(default=None, min_length=1, max_length=255)
    web_search_model_id: str | None = Field(default=None, min_length=1, max_length=255)

    @model_validator(mode="after")
    def validate_memory_cross_product(
        self,
    ) -> SequentialAgentRunCompositionPresetDocumentRequest:
        selections = (
            self.memory_plugin_id,
            self.memory_recall_provider_id,
            self.memory_observe_provider_id,
            self.memory_scope_id,
        )
        if self.memory_mode == "disabled" and any(value is not None for value in selections):
            raise ValueError("disabled Memory requires null Memory selections.")
        if self.memory_mode == "bound" and any(value is None for value in selections):
            raise ValueError("bound Memory requires every Memory selection.")
        for label, tool_selections in (
            (
                "image generation",
                (
                    self.image_generation_provider_id,
                    self.image_generation_provider_plugin_id,
                    self.image_generation_model_id,
                ),
            ),
            (
                "web search",
                (
                    self.web_search_provider_id,
                    self.web_search_provider_plugin_id,
                    self.web_search_model_id,
                ),
            ),
        ):
            if not all(value is None for value in tool_selections) and any(
                value is None for value in tool_selections
            ):
                raise ValueError(f"{label} selection must be entirely null or selected.")
        return self


class SequentialAgentRunCompositionPresetReplaceRequest(
    SequentialAgentRunCompositionPresetDocumentRequest
):
    expected_revision: str = Field(pattern=_REVISION_PATTERN)


class SequentialAgentRunCompositionPresetDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: str = Field(pattern=_REVISION_PATTERN)


class SequentialAgentRunCompositionPresetDefaultSetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    preset_id: str = Field(pattern=_PRESET_ID_PATTERN)
    expected_revision: str = Field(pattern=_REVISION_PATTERN)


class SequentialAgentRunCompositionPresetDefaultClearRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_preset_id: str | None = Field(default=None, pattern=_PRESET_ID_PATTERN)
    expected_preset_revision: str | None = Field(default=None, pattern=_REVISION_PATTERN)


class SequentialAgentRunCompositionPresetResponse(BaseModel):
    family: Literal["agent.run.composition_preset.sequential_trusted_host.v1"]
    execution_profile: Literal["agent.run.sequential.trusted_host.v1"]
    preset_id: str
    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    compaction_provider_id: str | None
    compaction_provider_plugin_id: str | None
    memory_mode: Literal["disabled", "bound"]
    memory_plugin_id: str | None
    memory_recall_provider_id: str | None
    memory_observe_provider_id: str | None
    memory_scope_id: str | None
    computer_resource_reference: str
    revision: str
    status: Literal["active", "deleted"]
    created_at: str
    updated_at: str
    deleted_at: str | None
    availability: Literal["available", "unavailable", "indeterminate"]
    availability_reason: str | None

    @classmethod
    def from_projection(
        cls,
        projection: SequentialAgentRunCompositionPresetProjection,
        *,
        include_input_support: bool = False,
    ) -> (
        SequentialAgentRunCompositionPresetResponse
        | SequentialAgentRunCompositionPresetResponseV2
        | SequentialAgentRunCompositionPresetResponseV3
        | SequentialAgentRunCompositionPresetResponseV4
        | SequentialAgentRunCompositionPresetResponseV5
    ):
        if projection.family == "agent.run.composition_preset.sequential_trusted_host.v2":
            return SequentialAgentRunCompositionPresetResponseV2(**asdict(projection))
        if projection.family == "agent.run.composition_preset.sequential_trusted_host.v3":
            return SequentialAgentRunCompositionPresetResponseV3(**asdict(projection))
        if projection.family == "agent.run.composition_preset.sequential_trusted_host.v4":
            return SequentialAgentRunCompositionPresetResponseV4(**asdict(projection))
        if projection.family == "agent.run.composition_preset.sequential_trusted_host.v5":
            values = asdict(projection)
            if not include_input_support:
                values.pop("supports_image_input")
            return SequentialAgentRunCompositionPresetResponseV5(**values)
        return cls(**asdict(projection))


class SequentialAgentRunCompositionPresetResponseV2(BaseModel):
    family: Literal["agent.run.composition_preset.sequential_trusted_host.v2"]
    execution_profile: Literal["agent.run.sequential.conversation_tools_trusted_host.v3"]
    preset_id: str
    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    compaction_provider_id: str | None
    compaction_provider_plugin_id: str | None
    memory_mode: Literal["disabled", "bound"]
    memory_plugin_id: str | None
    memory_recall_provider_id: str | None
    memory_observe_provider_id: str | None
    memory_scope_id: str | None
    computer_resource_reference: str
    image_generation_provider_id: str | None
    image_generation_provider_plugin_id: str | None
    image_generation_model_id: str | None
    web_search_provider_id: str | None
    web_search_provider_plugin_id: str | None
    web_search_model_id: str | None
    revision: str
    status: Literal["active", "deleted"]
    created_at: str
    updated_at: str
    deleted_at: str | None
    availability: Literal["available", "unavailable", "indeterminate"]
    availability_reason: str | None


class SequentialAgentRunCompositionPresetResponseV3(BaseModel):
    family: Literal["agent.run.composition_preset.sequential_trusted_host.v3"]
    execution_profile: Literal["agent.run.sequential.conversation_tools_trusted_host.v4"]
    preset_id: str
    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    compaction_provider_id: str | None
    compaction_provider_plugin_id: str | None
    memory_mode: Literal["disabled", "bound"]
    memory_plugin_id: str | None
    memory_recall_provider_id: str | None
    memory_observe_provider_id: str | None
    memory_scope_id: str | None
    computer_resource_reference: str
    image_generation_provider_id: str | None
    image_generation_provider_plugin_id: str | None
    image_generation_model_id: str | None
    web_search_provider_id: str | None
    web_search_provider_plugin_id: str | None
    web_search_model_id: str | None
    revision: str
    status: Literal["active", "deleted"]
    created_at: str
    updated_at: str
    deleted_at: str | None
    availability: Literal["available", "unavailable", "indeterminate"]
    availability_reason: str | None


class SequentialAgentRunCompositionPresetResponseV4(SequentialAgentRunCompositionPresetResponseV3):
    family: Literal["agent.run.composition_preset.sequential_trusted_host.v4"]


class SequentialAgentRunCompositionPresetResponseV5(BaseModel):
    family: Literal["agent.run.composition_preset.sequential_trusted_host.v5"]
    execution_profile: Literal["agent.run.sequential.conversation_tools_trusted_host.v4"]
    preset_id: str
    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    compaction_provider_id: str | None
    compaction_provider_plugin_id: str | None
    memory_mode: Literal["disabled", "bound"]
    memory_plugin_id: str | None
    memory_recall_provider_id: str | None
    memory_observe_provider_id: str | None
    memory_scope_id: str | None
    computer_selection_id: str = Field(pattern=_SHA256_PATTERN)
    image_generation_provider_id: str | None
    image_generation_provider_plugin_id: str | None
    image_generation_model_id: str | None
    web_search_provider_id: str | None
    web_search_provider_plugin_id: str | None
    web_search_model_id: str | None
    revision: str
    status: Literal["active", "deleted"]
    created_at: str
    updated_at: str
    deleted_at: str | None
    availability: Literal["available", "unavailable", "indeterminate"]
    availability_reason: str | None
    supports_image_input: bool | None = Field(
        default=None, strict=True, exclude_if=lambda v: v is None
    )


class SequentialAgentRunCompositionPresetDefaultResponse(BaseModel):
    preset_id: str
    preset_revision: str
    set_at: str

    @classmethod
    def from_projection(
        cls,
        projection: SequentialAgentRunCompositionPresetDefaultProjection,
    ) -> SequentialAgentRunCompositionPresetDefaultResponse:
        return cls(
            preset_id=projection.preset_id,
            preset_revision=projection.preset_revision,
            set_at=projection.set_at,
        )


class SequentialAgentRunCompositionPresetMutationResponse(BaseModel):
    preset: (
        SequentialAgentRunCompositionPresetResponse
        | SequentialAgentRunCompositionPresetResponseV2
        | SequentialAgentRunCompositionPresetResponseV3
        | SequentialAgentRunCompositionPresetResponseV4
        | SequentialAgentRunCompositionPresetResponseV5
    )
    changed: bool

    @classmethod
    def from_projection(
        cls,
        projection: SequentialAgentRunCompositionPresetMutationProjection,
    ) -> SequentialAgentRunCompositionPresetMutationResponse:
        return cls(
            preset=SequentialAgentRunCompositionPresetResponse.from_projection(projection.preset),
            changed=projection.changed,
        )


class SequentialAgentRunCompositionPresetDefaultMutationResponse(BaseModel):
    default: SequentialAgentRunCompositionPresetDefaultResponse | None
    changed: bool

    @classmethod
    def from_projection(
        cls,
        projection: SequentialAgentRunCompositionPresetDefaultMutationProjection,
    ) -> SequentialAgentRunCompositionPresetDefaultMutationResponse:
        return cls(
            default=(
                None
                if projection.default is None
                else SequentialAgentRunCompositionPresetDefaultResponse.from_projection(
                    projection.default
                )
            ),
            changed=projection.changed,
        )


class SequentialAgentRunCompositionPresetListResponse(BaseModel):
    family: Literal["agent.run.composition_preset.sequential_trusted_host.v1"]
    execution_profile: Literal["agent.run.sequential.trusted_host.v1"]
    limit: int
    returned_count: int
    next_after_preset_id: str | None
    default: SequentialAgentRunCompositionPresetDefaultResponse | None
    presets: list[
        SequentialAgentRunCompositionPresetResponse
        | SequentialAgentRunCompositionPresetResponseV2
        | SequentialAgentRunCompositionPresetResponseV3
        | SequentialAgentRunCompositionPresetResponseV4
        | SequentialAgentRunCompositionPresetResponseV5
    ]

    @classmethod
    def from_projection(
        cls,
        projection: SequentialAgentRunCompositionPresetListProjection,
        *,
        include_input_support: bool = False,
    ) -> SequentialAgentRunCompositionPresetListResponse:
        return cls(
            family=projection.family,
            execution_profile=projection.execution_profile,
            limit=projection.limit,
            returned_count=projection.returned_count,
            next_after_preset_id=projection.next_after_preset_id,
            default=(
                None
                if projection.default is None
                else SequentialAgentRunCompositionPresetDefaultResponse.from_projection(
                    projection.default
                )
            ),
            presets=[
                SequentialAgentRunCompositionPresetResponse.from_projection(
                    preset, include_input_support=include_input_support
                )
                for preset in projection.presets
            ],
        )
