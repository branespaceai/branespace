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


class SequentialAgentRunCompositionPresetDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    display_name: str = Field(min_length=1, max_length=128)
    agent_provider_id: str = Field(min_length=1, max_length=255)
    agent_provider_plugin_id: str = Field(min_length=1, max_length=255)
    model_provider_id: str = Field(min_length=1, max_length=255)
    model_provider_plugin_id: str = Field(min_length=1, max_length=255)
    model_id: str = Field(min_length=1, max_length=255)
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
    ) -> SequentialAgentRunCompositionPresetResponse:
        return cls(**asdict(projection))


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
    preset: SequentialAgentRunCompositionPresetResponse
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
    presets: list[SequentialAgentRunCompositionPresetResponse]

    @classmethod
    def from_projection(
        cls,
        projection: SequentialAgentRunCompositionPresetListProjection,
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
                SequentialAgentRunCompositionPresetResponse.from_projection(preset)
                for preset in projection.presets
            ],
        )
