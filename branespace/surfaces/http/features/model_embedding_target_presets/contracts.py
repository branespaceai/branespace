from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class ModelEmbeddingTargetPresetEndpointError(RuntimeError):
    pass


class ModelEmbeddingTargetPresetEndpointConflict(ModelEmbeddingTargetPresetEndpointError):
    pass


class ModelEmbeddingTargetPresetEndpointNotFound(ModelEmbeddingTargetPresetEndpointError):
    pass


class ModelEmbeddingTargetPresetEndpointRejected(ModelEmbeddingTargetPresetEndpointError):
    pass


class ModelEmbeddingTargetPresetEndpointUnavailable(ModelEmbeddingTargetPresetEndpointError):
    pass


class ModelEmbeddingTargetPresetEndpointOutcomeUnknown(
    ModelEmbeddingTargetPresetEndpointUnavailable
):
    pass


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetProjection:
    family: str
    preset_id: str
    display_name: str
    embedding_provider_id: str
    embedding_provider_plugin_id: str
    embedding_model_id: str
    revision: str
    status: str
    created_at: str
    updated_at: str
    deleted_at: str | None
    availability: str
    availability_reason: str | None
    resolved_vector_space_digest: str | None


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetDefaultProjection:
    preset_id: str
    preset_revision: str
    set_at: str


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetMutationProjection:
    preset: ModelEmbeddingTargetPresetProjection
    changed: bool


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetDefaultMutationProjection:
    default: ModelEmbeddingTargetPresetDefaultProjection | None
    changed: bool


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetListProjection:
    family: str
    limit: int
    returned_count: int
    next_after_preset_id: str | None
    default: ModelEmbeddingTargetPresetDefaultProjection | None
    presets: tuple[ModelEmbeddingTargetPresetProjection, ...]


class ModelEmbeddingTargetPresetEndpoint(Protocol):
    def list_presets(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
    ) -> ModelEmbeddingTargetPresetListProjection: ...

    def get_preset(
        self,
        *,
        preset_id: str,
    ) -> ModelEmbeddingTargetPresetProjection: ...

    def create_preset(
        self,
        *,
        display_name: str,
        embedding_provider_id: str,
        embedding_provider_plugin_id: str,
        embedding_model_id: str,
    ) -> ModelEmbeddingTargetPresetMutationProjection: ...

    def replace_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        display_name: str,
        embedding_provider_id: str,
        embedding_provider_plugin_id: str,
        embedding_model_id: str,
    ) -> ModelEmbeddingTargetPresetMutationProjection: ...

    def delete_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> ModelEmbeddingTargetPresetMutationProjection: ...

    def set_default(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> ModelEmbeddingTargetPresetDefaultMutationProjection: ...

    def clear_default(
        self,
        *,
        expected_preset_id: str | None,
        expected_preset_revision: str | None,
    ) -> ModelEmbeddingTargetPresetDefaultMutationProjection: ...
