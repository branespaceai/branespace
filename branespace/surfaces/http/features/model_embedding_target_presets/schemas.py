from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .contracts import (
    ModelEmbeddingTargetPresetDefaultMutationProjection,
    ModelEmbeddingTargetPresetDefaultProjection,
    ModelEmbeddingTargetPresetListProjection,
    ModelEmbeddingTargetPresetMutationProjection,
    ModelEmbeddingTargetPresetProjection,
)

_PRESET_ID_PATTERN = r"^embed_preset_[0-9a-f]{32}$"
_REVISION_PATTERN = r"^rev_[0-9a-f]{32}$"


class ModelEmbeddingTargetPresetDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    display_name: str = Field(min_length=1, max_length=128)
    embedding_provider_id: str = Field(min_length=1, max_length=255)
    embedding_provider_plugin_id: str = Field(min_length=1, max_length=255)
    embedding_model_id: str = Field(min_length=1, max_length=255)


class ModelEmbeddingTargetPresetReplaceRequest(ModelEmbeddingTargetPresetDocumentRequest):
    expected_revision: str = Field(pattern=_REVISION_PATTERN)


class ModelEmbeddingTargetPresetDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: str = Field(pattern=_REVISION_PATTERN)


class ModelEmbeddingTargetPresetDefaultSetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    preset_id: str = Field(pattern=_PRESET_ID_PATTERN)
    expected_revision: str = Field(pattern=_REVISION_PATTERN)


class ModelEmbeddingTargetPresetDefaultClearRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_preset_id: str | None = Field(default=None, pattern=_PRESET_ID_PATTERN)
    expected_preset_revision: str | None = Field(default=None, pattern=_REVISION_PATTERN)


class ModelEmbeddingTargetPresetResponse(BaseModel):
    family: Literal["model.embedding_target_preset.v1"]
    preset_id: str
    display_name: str
    embedding_provider_id: str
    embedding_provider_plugin_id: str
    embedding_model_id: str
    revision: str
    status: Literal["active", "deleted"]
    created_at: str
    updated_at: str
    deleted_at: str | None
    availability: Literal["available", "unavailable", "indeterminate"]
    availability_reason: str | None
    resolved_vector_space_digest: str | None

    @classmethod
    def from_projection(
        cls,
        projection: ModelEmbeddingTargetPresetProjection,
    ) -> ModelEmbeddingTargetPresetResponse:
        return cls(
            family=projection.family,
            preset_id=projection.preset_id,
            display_name=projection.display_name,
            embedding_provider_id=projection.embedding_provider_id,
            embedding_provider_plugin_id=projection.embedding_provider_plugin_id,
            embedding_model_id=projection.embedding_model_id,
            revision=projection.revision,
            status=projection.status,
            created_at=projection.created_at,
            updated_at=projection.updated_at,
            deleted_at=projection.deleted_at,
            availability=projection.availability,
            availability_reason=projection.availability_reason,
            resolved_vector_space_digest=projection.resolved_vector_space_digest,
        )


class ModelEmbeddingTargetPresetDefaultResponse(BaseModel):
    preset_id: str
    preset_revision: str
    set_at: str

    @classmethod
    def from_projection(
        cls,
        projection: ModelEmbeddingTargetPresetDefaultProjection,
    ) -> ModelEmbeddingTargetPresetDefaultResponse:
        return cls(
            preset_id=projection.preset_id,
            preset_revision=projection.preset_revision,
            set_at=projection.set_at,
        )


class ModelEmbeddingTargetPresetMutationResponse(BaseModel):
    preset: ModelEmbeddingTargetPresetResponse
    changed: bool

    @classmethod
    def from_projection(
        cls,
        projection: ModelEmbeddingTargetPresetMutationProjection,
    ) -> ModelEmbeddingTargetPresetMutationResponse:
        return cls(
            preset=ModelEmbeddingTargetPresetResponse.from_projection(projection.preset),
            changed=projection.changed,
        )


class ModelEmbeddingTargetPresetDefaultMutationResponse(BaseModel):
    default: ModelEmbeddingTargetPresetDefaultResponse | None
    changed: bool

    @classmethod
    def from_projection(
        cls,
        projection: ModelEmbeddingTargetPresetDefaultMutationProjection,
    ) -> ModelEmbeddingTargetPresetDefaultMutationResponse:
        return cls(
            default=(
                None
                if projection.default is None
                else ModelEmbeddingTargetPresetDefaultResponse.from_projection(projection.default)
            ),
            changed=projection.changed,
        )


class ModelEmbeddingTargetPresetListResponse(BaseModel):
    family: Literal["model.embedding_target_preset.v1"]
    limit: int
    returned_count: int
    next_after_preset_id: str | None
    default: ModelEmbeddingTargetPresetDefaultResponse | None
    presets: list[ModelEmbeddingTargetPresetResponse]

    @classmethod
    def from_projection(
        cls,
        projection: ModelEmbeddingTargetPresetListProjection,
    ) -> ModelEmbeddingTargetPresetListResponse:
        return cls(
            family=projection.family,
            limit=projection.limit,
            returned_count=projection.returned_count,
            next_after_preset_id=projection.next_after_preset_id,
            default=(
                None
                if projection.default is None
                else ModelEmbeddingTargetPresetDefaultResponse.from_projection(projection.default)
            ),
            presets=[
                ModelEmbeddingTargetPresetResponse.from_projection(preset)
                for preset in projection.presets
            ],
        )
