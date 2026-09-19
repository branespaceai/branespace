from __future__ import annotations

from dataclasses import replace

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.models.inference.bindings import (
    MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
    MODEL_INFER_PRIMARY_PROVIDER_ROLE,
    ModelInferenceProviderBindingContext,
    ModelInferenceProviderBindingContextBinding,
    model_inference_binding_context_digest,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

_PROVIDER_MANIFEST_DIGEST = "sha256:" + ("2" * 64)
_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("3" * 64)
_MODEL_CONTRACT_DIGEST = "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"


def _memory_owner_activation() -> ActivatedPluginManifestDigest:
    return ActivatedPluginManifestDigest(
        plugin_id="ai.branespace.memory.fixture",
        manifest_digest=_PROVIDER_MANIFEST_DIGEST,
        runtime_artifact_revision=_RUNTIME_ARTIFACT_REVISION,
    )


def _retention_inference_dependency(
    *,
    caller_activation: ActivatedPluginManifestDigest | None = None,
    provider_suffix: str = "retention",
    claimed_binding_digest: str | None = None,
    composite: bool = False,
) -> MemoryRetentionInferenceDependency:
    if caller_activation is None:
        caller_activation = _memory_owner_activation()
    provider = ActiveCapabilityProviderDescriptor(
        provider_id=f"fixture.model.{provider_suffix}",
        provider_plugin_id="ai.branespace.model.fixture",
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH,
    )
    activation = ActivatedPluginManifestDigest(
        plugin_id=provider.provider_plugin_id,
        manifest_digest="sha256:" + ("5" * 64),
        runtime_artifact_revision="sha256:" + ("6" * 64),
    )
    contract = ProviderContractSidecarResult(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        activated_manifest_digest=activation.manifest_digest,
        runtime_artifact_revision=activation.runtime_artifact_revision,
        steward_plugin_id="ai.branespace.core.models",
        contract_id="model.infer.v1",
        contract_digest=_MODEL_CONTRACT_DIGEST,
    )
    scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        model_id=f"fixture-{provider_suffix}-model",
        data_egress_class=DATA_EGRESS_CLASS_NONE,
        connection_type_id=None,
    )
    primary = ModelInferenceProviderBindingContextBinding(
        role=MODEL_INFER_PRIMARY_PROVIDER_ROLE,
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH.value,
    )
    downstream = None
    bindings = (primary,)
    execution_profile = None
    if composite:
        downstream = ModelInferenceProviderBindingContextBinding(
            role=MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
            provider_id="fixture.model.downstream",
            provider_plugin_id="ai.branespace.model.downstream",
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH.value,
        )
        bindings = (primary, downstream)
        execution_profile = MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE
    binding_context = ModelInferenceProviderBindingContext(
        state="ready",
        downstream_required=composite,
        execution_profile=execution_profile,
        binding_digest="sha256:" + ("0" * 64),
        primary=primary,
        downstream=downstream,
        bindings=bindings,
    )
    binding_context = replace(
        binding_context,
        binding_digest=(
            claimed_binding_digest
            if claimed_binding_digest is not None
            else model_inference_binding_context_digest(binding_context)
        ),
    )
    return MemoryRetentionInferenceDependency(
        caller_activation=caller_activation,
        provider=provider,
        provider_activation=activation,
        provider_contract=contract,
        authority_scope=scope,
        binding_context=binding_context,
    )
