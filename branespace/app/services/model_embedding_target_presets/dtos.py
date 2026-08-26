from __future__ import annotations

from dataclasses import dataclass

MODEL_EMBEDDING_TARGET_PRESET_AVAILABLE = "available"
MODEL_EMBEDDING_TARGET_PRESET_UNAVAILABLE = "unavailable"
MODEL_EMBEDDING_TARGET_PRESET_INDETERMINATE = "indeterminate"


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetResult:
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


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetMutationResult:
    preset: ModelEmbeddingTargetPresetResult
    changed: bool


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetDefaultResult:
    preset_id: str
    preset_revision: str
    set_at: str


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetDefaultMutationResult:
    default: ModelEmbeddingTargetPresetDefaultResult | None
    changed: bool


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetListResult:
    family: str
    limit: int
    returned_count: int
    next_after_preset_id: str | None
    default: ModelEmbeddingTargetPresetDefaultResult | None
    presets: tuple[ModelEmbeddingTargetPresetResult, ...]


@dataclass(frozen=True, slots=True)
class ModelEmbeddingTargetPresetAvailabilityResult:
    state: str
    reason: str | None
    resolved_vector_space_digest: str | None

    def __post_init__(self) -> None:
        states = {
            MODEL_EMBEDDING_TARGET_PRESET_AVAILABLE,
            MODEL_EMBEDDING_TARGET_PRESET_UNAVAILABLE,
            MODEL_EMBEDDING_TARGET_PRESET_INDETERMINATE,
        }
        if self.state not in states:
            raise ValueError("embedding preset availability state is invalid.")
        if self.state == MODEL_EMBEDDING_TARGET_PRESET_AVAILABLE:
            if self.reason is not None:
                raise ValueError("available embedding preset must not have a reason.")
            if not isinstance(
                self.resolved_vector_space_digest, str
            ) or not self.resolved_vector_space_digest.startswith("sha256:"):
                raise ValueError(
                    "available embedding preset requires an exact vector-space digest."
                )
            return
        if self.resolved_vector_space_digest is not None:
            raise ValueError("unavailable embedding preset must not expose a vector space.")
        if (
            not isinstance(self.reason, str)
            or not self.reason
            or self.reason != self.reason.strip()
            or len(self.reason.encode("utf-8")) > 160
        ):
            raise ValueError("unavailable embedding preset requires a bounded reason.")
