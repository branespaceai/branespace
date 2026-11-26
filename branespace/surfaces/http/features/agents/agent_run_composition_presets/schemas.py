from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from branespace.kernel.domain.models.reasoning import ReasoningEffort

from .contracts import (
    AgentRunCompositionPresetDefaultMutationProjection,
    AgentRunCompositionPresetDefaultProjection,
    AgentRunCompositionPresetListProjection,
    AgentRunCompositionPresetMutationProjection,
    AgentRunCompositionPresetProjection,
)

_PRESET_ID_PATTERN = r"^preset_[0-9a-f]{32}$"
_REVISION_PATTERN = r"^rev_[0-9a-f]{32}$"


class ProfileReasoningPreference(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    effort: ReasoningEffort | None


class ProfileReasoningChange(ProfileReasoningPreference):
    expected_effort: ReasoningEffort | None
    expected_revision: str = Field(pattern=r"^rev_[0-9a-f]{32}$")


class AgentRunCompositionPresetDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    display_name: str = Field(min_length=1, max_length=128)
    agent_provider_id: str = Field(min_length=1, max_length=255)
    agent_provider_plugin_id: str = Field(min_length=1, max_length=255)
    model_provider_id: str = Field(min_length=1, max_length=255)
    model_provider_plugin_id: str = Field(min_length=1, max_length=255)
    model_id: str = Field(min_length=1, max_length=255)
    compaction_provider_id: str | None = Field(default=None, min_length=1, max_length=255)
    compaction_provider_plugin_id: str | None = Field(default=None, min_length=1, max_length=255)


class AgentRunCompositionPresetReplaceRequest(AgentRunCompositionPresetDocumentRequest):
    expected_revision: str = Field(pattern=_REVISION_PATTERN)


class AgentRunCompositionPresetDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: str = Field(pattern=_REVISION_PATTERN)


class AgentRunCompositionPresetDefaultSetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    preset_id: str = Field(pattern=_PRESET_ID_PATTERN)
    expected_revision: str = Field(pattern=_REVISION_PATTERN)


class AgentRunCompositionPresetDefaultClearRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_preset_id: str | None = Field(default=None, pattern=_PRESET_ID_PATTERN)
    expected_preset_revision: str | None = Field(default=None, pattern=_REVISION_PATTERN)


class AgentRunCompositionPresetResponse(BaseModel):
    family: Literal["agent.run.composition_preset.model_only.v1"]
    execution_profile: Literal["agent.run.single_move.model_only.v1"]
    preset_id: str
    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    compaction_provider_id: str | None
    compaction_provider_plugin_id: str | None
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

    @classmethod
    def from_projection(
        cls,
        projection: AgentRunCompositionPresetProjection,
        *,
        include_input_support: bool = False,
    ) -> AgentRunCompositionPresetResponse:
        return cls(
            family=projection.family,
            execution_profile=projection.execution_profile,
            preset_id=projection.preset_id,
            display_name=projection.display_name,
            agent_provider_id=projection.agent_provider_id,
            agent_provider_plugin_id=projection.agent_provider_plugin_id,
            model_provider_id=projection.model_provider_id,
            model_provider_plugin_id=projection.model_provider_plugin_id,
            model_id=projection.model_id,
            compaction_provider_id=projection.compaction_provider_id,
            compaction_provider_plugin_id=projection.compaction_provider_plugin_id,
            revision=projection.revision,
            status=projection.status,
            created_at=projection.created_at,
            updated_at=projection.updated_at,
            deleted_at=projection.deleted_at,
            availability=projection.availability,
            availability_reason=projection.availability_reason,
            supports_image_input=projection.supports_image_input if include_input_support else None,
        )


class AgentRunCompositionPresetDefaultResponse(BaseModel):
    preset_id: str
    preset_revision: str
    set_at: str

    @classmethod
    def from_projection(
        cls,
        projection: AgentRunCompositionPresetDefaultProjection,
    ) -> AgentRunCompositionPresetDefaultResponse:
        return cls(
            preset_id=projection.preset_id,
            preset_revision=projection.preset_revision,
            set_at=projection.set_at,
        )


class AgentRunCompositionPresetMutationResponse(BaseModel):
    preset: AgentRunCompositionPresetResponse
    changed: bool

    @classmethod
    def from_projection(
        cls,
        projection: AgentRunCompositionPresetMutationProjection,
    ) -> AgentRunCompositionPresetMutationResponse:
        return cls(
            preset=AgentRunCompositionPresetResponse.from_projection(projection.preset),
            changed=projection.changed,
        )


class AgentRunCompositionPresetDefaultMutationResponse(BaseModel):
    default: AgentRunCompositionPresetDefaultResponse | None
    changed: bool

    @classmethod
    def from_projection(
        cls,
        projection: AgentRunCompositionPresetDefaultMutationProjection,
    ) -> AgentRunCompositionPresetDefaultMutationResponse:
        return cls(
            default=(
                None
                if projection.default is None
                else AgentRunCompositionPresetDefaultResponse.from_projection(projection.default)
            ),
            changed=projection.changed,
        )


class AgentRunCompositionPresetListResponse(BaseModel):
    family: Literal["agent.run.composition_preset.model_only.v1"]
    execution_profile: Literal["agent.run.single_move.model_only.v1"]
    limit: int
    returned_count: int
    next_after_preset_id: str | None
    default: AgentRunCompositionPresetDefaultResponse | None
    presets: list[AgentRunCompositionPresetResponse]

    @classmethod
    def from_projection(
        cls,
        projection: AgentRunCompositionPresetListProjection,
        *,
        include_input_support: bool = False,
    ) -> AgentRunCompositionPresetListResponse:
        return cls(
            family=projection.family,
            execution_profile=projection.execution_profile,
            limit=projection.limit,
            returned_count=projection.returned_count,
            next_after_preset_id=projection.next_after_preset_id,
            default=(
                None
                if projection.default is None
                else AgentRunCompositionPresetDefaultResponse.from_projection(projection.default)
            ),
            presets=[
                AgentRunCompositionPresetResponse.from_projection(
                    preset, include_input_support=include_input_support
                )
                for preset in projection.presets
            ],
        )
