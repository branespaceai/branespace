"""Interpret model metadata under the provider's exact declared contract."""

from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.models.model_embedding_multimodal import (
    MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
    MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
    ModelMultimodalEmbeddingVectorSpace,
)

from .dtos import MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON, ModelProviderOptionsError


def resolve_embedding_vector_space(*, provider, artifact_digest, model_id, target, sidecars):
    """Never infer image support from a model name or from inference metadata."""
    multimodal = "aligned_modalities" in target
    contract_id, contract_digest, value_type = (
        (
            MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
            MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
            ModelMultimodalEmbeddingVectorSpace,
        )
        if multimodal
        else (MODEL_EMBED_CONTRACT_ID, MODEL_EMBED_CONTRACT_DIGEST, ModelEmbeddingVectorSpace)
    )
    matches = tuple(
        item
        for item in sidecars
        if item.steward_plugin_id == MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID
        and item.contract_id == contract_id
        and item.contract_digest == contract_digest
    )
    if len(matches) != 1:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    try:
        return value_type.from_resolved_target(
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            provider_artifact_digest=artifact_digest,
            model_id=model_id,
            resolved_target=target,
        )
    except ValueError:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON) from None


def supports_image_documents(vector_space) -> bool:
    """Text queries must retrieve both text and images in this exact space."""
    if type(vector_space) is ModelEmbeddingVectorSpace:
        return False
    if type(vector_space) is not ModelMultimodalEmbeddingVectorSpace:
        raise ValueError("embedding model metadata is unavailable")
    space = ModelMultimodalEmbeddingVectorSpace.from_payload(vector_space.payload)
    return {"text:text", "text:raster_image"}.issubset(space.payload["retrieval_pairings"])
