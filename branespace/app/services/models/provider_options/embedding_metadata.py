"""Interpret model metadata under the provider's exact declared contract."""

import re

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
    ProviderContractSidecarResult,
)
from branespace.app.services.extensions.runtime.facets.model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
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
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor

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


_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


def _validated_provider_sidecars(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider: ActiveCapabilityProviderDescriptor,
    activation: ActivatedPluginManifestDigest,
) -> tuple[ProviderContractSidecarResult, ...]:
    candidates = tuple(
        candidate
        for candidate in runtime_snapshot.provider_contract_sidecars
        if candidate.provider_id == provider.provider_id
        and candidate.provider_plugin_id == provider.provider_plugin_id
        and candidate.capability_name == provider.capability_name
    )
    if not candidates or activation.runtime_artifact_revision is None:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)

    exact_sidecars: list[ProviderContractSidecarResult] = []
    identities: set[tuple[str, str, str]] = set()
    for candidate in candidates:
        if type(candidate) is not ProviderContractSidecarResult:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        exact = ProviderContractSidecarResult(
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            capability_name=provider.capability_name,
            activated_manifest_digest=candidate.activated_manifest_digest,
            runtime_artifact_revision=candidate.runtime_artifact_revision,
            steward_plugin_id=candidate.steward_plugin_id,
            contract_id=candidate.contract_id,
            contract_digest=candidate.contract_digest,
        )
        identity = (exact.steward_plugin_id, exact.contract_id, exact.contract_digest)
        if (
            candidate != exact
            or exact.activated_manifest_digest != activation.manifest_digest
            or exact.runtime_artifact_revision != activation.runtime_artifact_revision
            or identity in identities
        ):
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        identities.add(identity)
        exact_sidecars.append(exact)
    return tuple(
        sorted(
            exact_sidecars,
            key=lambda sidecar: (
                sidecar.steward_plugin_id,
                sidecar.contract_id,
                sidecar.contract_digest,
            ),
        )
    )


def _selected_provider_artifact_digest(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider: ActiveCapabilityProviderDescriptor,
    activation: ActivatedPluginManifestDigest,
) -> str:
    runtime_revision = activation.runtime_artifact_revision
    if runtime_revision is None:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    if provider.capability_name != MODEL_EMBED_CAPABILITY_NAME:
        return runtime_revision

    matches = tuple(
        facet
        for facet in runtime_snapshot.model_embedding_runtime_artifact_facets
        if type(facet) is ModelEmbeddingProviderRuntimeArtifactFacet
        and facet.provider_id == provider.provider_id
        and facet.provider_plugin_id == provider.provider_plugin_id
        and facet.capability_name == provider.capability_name
    )
    if len(matches) != 1:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    facet = matches[0]
    if (
        facet.provider != provider
        or facet.activated_manifest_digest != activation.manifest_digest
        or facet.runtime_artifact_revision != runtime_revision
        or _SHA256_DIGEST_PATTERN.fullmatch(facet.provider_artifact_digest) is None
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    return facet.provider_artifact_digest
