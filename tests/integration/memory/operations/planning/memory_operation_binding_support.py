from __future__ import annotations

from collections.abc import Mapping

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDependencyProfile,
    MemoryQueryEmbeddingDependency,
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from tests.support.memory.operations.operation_bindings import (
    _RUNTIME_ARTIFACT_REVISION,
    _memory_owner_activation,
)

_CALLER_MANIFEST_DIGEST = "sha256:" + ("1" * 64)


class _StringSubclass(str):
    pass


class _MemoryScopeProfileSubclass(MemoryScopeProfile):
    pass


class _ActivatedPluginManifestDigestSubclass(ActivatedPluginManifestDigest):
    pass


class _ActiveCapabilityProviderDescriptorSubclass(ActiveCapabilityProviderDescriptor):
    pass


class _ProviderContractSidecarResultSubclass(ProviderContractSidecarResult):
    pass


class _MemoryRetentionInferenceDependencySubclass(MemoryRetentionInferenceDependency):
    pass


class _MemoryQueryEmbeddingDependencySubclass(MemoryQueryEmbeddingDependency):
    pass


class _MemoryDependencyProfileSubclass(MemoryDependencyProfile):
    pass


def _profiles(dependency: MemoryDependencyProfile) -> dict[str, object]:
    return {
        "memory_scope": MemoryScopeProfile("agent.memory_scope.personal.v1"),
        "recipient": MemoryRecipientProfile("agent.memory_recipient.engine.v1"),
        "downstream_flow": MemoryDownstreamFlowProfile("agent.memory_flow.model.v1"),
        "policy": MemoryPolicyProfile("agent.memory_policy.local_first.v1"),
        "limits": MemoryLimitsProfile("agent.memory_limits.bounded.v1"),
        "dependency": dependency,
    }


def _binding_arguments(capability_name: str) -> dict[str, object]:
    if capability_name == MEMORY_OBSERVE_CAPABILITY_NAME:
        steward_plugin_id = MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID
        contract_id = MEMORY_OBSERVE_CONTRACT_ID
        contract_digest = MEMORY_OBSERVE_CONTRACT_DIGEST
    elif capability_name == MEMORY_RECALL_CAPABILITY_NAME:
        steward_plugin_id = MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID
        contract_id = MEMORY_RECALL_CONTRACT_ID
        contract_digest = MEMORY_RECALL_CONTRACT_DIGEST
    else:
        raise AssertionError("test capability must be an exact Memory operation")
    provider = ActiveCapabilityProviderDescriptor(
        provider_id="fixture.memory.provider",
        provider_plugin_id="ai.branespace.memory.fixture",
        capability_name=capability_name,
        risk_class=RiskClass.HIGH,
    )
    provider_activation = _memory_owner_activation()
    if capability_name == MEMORY_OBSERVE_CAPABILITY_NAME:
        dependency = MemoryDependencyProfile.for_observe(
            "agent.memory_dependencies.default.v1",
            provider_activation,
        )
    else:
        dependency = MemoryDependencyProfile.for_recall(
            "agent.memory_dependencies.default.v1",
            provider_activation,
        )
    return {
        "caller_activation": ActivatedPluginManifestDigest(
            plugin_id="ai.branespace.agent.fixture",
            manifest_digest=_CALLER_MANIFEST_DIGEST,
        ),
        "provider": provider,
        "provider_activation": provider_activation,
        "provider_contract": ProviderContractSidecarResult(
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            capability_name=capability_name,
            activated_manifest_digest=provider_activation.manifest_digest,
            runtime_artifact_revision=_RUNTIME_ARTIFACT_REVISION,
            steward_plugin_id=steward_plugin_id,
            contract_id=contract_id,
            contract_digest=contract_digest,
        ),
        "participant_ordinal": 2,
        "participant_required": False,
        **_profiles(dependency),
    }


def _embedding_binding(
    owner_activation: ActivatedPluginManifestDigest,
    *,
    suffix: str = "one",
) -> ModelEmbeddingOperationBindingContext:
    artifact_revision = "sha256:" + ("7" * 64)
    provider_id = f"fixture.embedding.{suffix}"
    provider_plugin_id = f"ai.branespace.embedding.{suffix}"
    model_id = f"fixture-embedding-{suffix}"
    vector_space = ModelEmbeddingVectorSpace.from_resolved_target(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_artifact_digest=artifact_revision,
        model_id=model_id,
        resolved_target={
            "revision_kind": "immutable",
            "revision_id": f"fixture.embedding.weights.{suffix}.v1",
            "dimensions": 2,
            "query_preprocessing_id": f"fixture.embedding.query.{suffix}.v1",
            "document_preprocessing_id": f"fixture.embedding.document.{suffix}.v1",
            "normalization": "none",
        },
    )
    return ModelEmbeddingOperationBindingContext(
        caller_plugin_id=owner_activation.plugin_id,
        caller_activated_manifest_digest=owner_activation.manifest_digest,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_activated_manifest_digest="sha256:" + ("8" * 64),
        provider_runtime_artifact_revision=artifact_revision,
        provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        data_egress_class=DATA_EGRESS_CLASS_NONE,
        connection_type_id=None,
        risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS.value,
        contract_steward_plugin_id=MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_EMBED_CONTRACT_ID,
        contract_digest=MODEL_EMBED_CONTRACT_DIGEST,
        model_id=model_id,
        vector_space=vector_space,
    )


def _nested_field_names(value: object) -> set[str]:
    if isinstance(value, Mapping):
        return set(value) | {
            field_name for item in value.values() for field_name in _nested_field_names(item)
        }
    if isinstance(value, tuple | list):
        return {field_name for item in value for field_name in _nested_field_names(item)}
    return set()
