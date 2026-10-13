from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE,
    MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
    inspect_model_provider_option,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    ModelEmbeddingVectorSpace,
)

from .dtos import (
    MODEL_EMBEDDING_TARGET_PRESET_AVAILABLE,
    MODEL_EMBEDDING_TARGET_PRESET_INDETERMINATE,
    MODEL_EMBEDDING_TARGET_PRESET_UNAVAILABLE,
    ModelEmbeddingTargetPresetAvailabilityResult,
    ModelEmbeddingTargetPresetResult,
)

PRESET_DELETED_REASON = "The embedding preset is deleted."
PROVIDER_UNAVAILABLE_REASON = "The exact embedding provider is unavailable."
PROVIDER_AMBIGUOUS_REASON = "The embedding provider identity is ambiguous."
PROVIDER_CAPABILITY_REASON = "The selected provider does not provide model.embed."
PROVIDER_PLUGIN_DRIFT_REASON = "The embedding provider is owned by a different plugin."
MODEL_REJECTED_REASON = "The selected embedding model is unavailable from the exact provider."
MODEL_INSPECTION_INDETERMINATE_REASON = (
    "Current embedding model availability could not be inspected."
)
VECTOR_SPACE_INVALID_REASON = "The provider returned no exact embedding vector space."


def inspect_model_embedding_target_preset_availability(
    preset: ModelEmbeddingTargetPresetResult,
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    storage_provider=None,
) -> ModelEmbeddingTargetPresetAvailabilityResult:
    if preset.status != "active":
        return _unavailable(PRESET_DELETED_REASON)
    providers = tuple(
        provider
        for provider in runtime_snapshot.active_capabilities.descriptors()
        if provider.provider_id == preset.embedding_provider_id
    )
    if not providers:
        return _unavailable(PROVIDER_UNAVAILABLE_REASON)
    if len(providers) != 1:
        return _indeterminate(PROVIDER_AMBIGUOUS_REASON)
    provider = providers[0]
    if provider.capability_name != MODEL_EMBED_CAPABILITY_NAME:
        return _unavailable(PROVIDER_CAPABILITY_REASON)
    if provider.provider_plugin_id != preset.embedding_provider_plugin_id:
        return _unavailable(PROVIDER_PLUGIN_DRIFT_REASON)

    inspection = inspect_model_provider_option(
        home=home,
        storage_provider=storage_provider,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        provider_id=preset.embedding_provider_id,
        model_id=preset.embedding_model_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
    )
    if inspection.state == MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE:
        option = inspection.option
        if (
            option is None
            or option.provider_plugin_id != preset.embedding_provider_plugin_id
            or not isinstance(option.vector_space, ModelEmbeddingVectorSpace)
        ):
            return _unavailable(VECTOR_SPACE_INVALID_REASON)
        return ModelEmbeddingTargetPresetAvailabilityResult(
            state=MODEL_EMBEDDING_TARGET_PRESET_AVAILABLE,
            reason=None,
            resolved_vector_space_digest=option.vector_space.digest,
        )
    if inspection.state == MODEL_PROVIDER_OPTION_INSPECTION_REJECTED:
        return _unavailable(MODEL_REJECTED_REASON)
    return _indeterminate(MODEL_INSPECTION_INDETERMINATE_REASON)


def _unavailable(reason: str) -> ModelEmbeddingTargetPresetAvailabilityResult:
    return ModelEmbeddingTargetPresetAvailabilityResult(
        state=MODEL_EMBEDDING_TARGET_PRESET_UNAVAILABLE,
        reason=reason,
        resolved_vector_space_digest=None,
    )


def _indeterminate(reason: str) -> ModelEmbeddingTargetPresetAvailabilityResult:
    return ModelEmbeddingTargetPresetAvailabilityResult(
        state=MODEL_EMBEDDING_TARGET_PRESET_INDETERMINATE,
        reason=reason,
        resolved_vector_space_digest=None,
    )
