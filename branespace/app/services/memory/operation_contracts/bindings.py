from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID,
    MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_ID,
    MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_VERSION,
    MEMORY_DOWNSTREAM_FLOW_PROFILE_SCHEMA_ID,
    MEMORY_LIMITS_PROFILE_SCHEMA_ID,
    MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
    MEMORY_POLICY_PROFILE_SCHEMA_ID,
    MEMORY_RECIPIENT_PROFILE_SCHEMA_ID,
    MEMORY_SCOPE_PROFILE_SCHEMA_ID,
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryOperationProfileValidationError,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
    validate_memory_operation_profile_id,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
)
from branespace.app.services.models.inference.bindings import (
    MODEL_INFER_PRIMARY_PROVIDER_ROLE,
    ModelInferenceProviderBindingContext,
    ModelInferenceProviderBindingContextBinding,
    model_inference_binding_context_digest,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsValidationError,
    validate_plugin_settings_revision,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveBinding,
    MemoryOperationAuthorityValidationError,
    MemoryRecallBinding,
)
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
    MODEL_EMBED_BINDING_SCHEMA_ID,
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_QUERY_PURPOSE,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelEmbeddingAuthorityScope,
    ModelEmbeddingAuthorityValidationError,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

MEMORY_OBSERVE_BINDING_INVALID_REASON = "Memory observe binding evidence is invalid."
MEMORY_RECALL_BINDING_INVALID_REASON = "Memory recall binding evidence is invalid."
MEMORY_OPERATION_DEPENDENCY_INVALID_REASON = "Memory operation dependency evidence is invalid."

MEMORY_RETENTION_INFERENCE_DEPENDENCY_SCHEMA_ID = (
    "memory.operation.retention_inference_dependency.v1"
)
MEMORY_RETENTION_STRUCTURED_INFERENCE_DEPENDENCY_SCHEMA_ID = (
    "memory.operation.retention_inference_dependency.structured.v1"
)
MEMORY_QUERY_EMBEDDING_DEPENDENCY_SCHEMA_ID = "memory.operation.query_embedding_dependency.v1"
MEMORY_DOCUMENT_EMBEDDING_DEPENDENCY_SCHEMA_ID = "memory.operation.document_embedding_dependency.v1"
MEMORY_OPERATION_DEPENDENCY_SCHEMA_VERSION = 1

MEMORY_RETENTION_INFERENCE_ROLE = "retention_inference"
MEMORY_QUERY_EMBEDDING_ROLE = "query_embedding"
MEMORY_DOCUMENT_EMBEDDING_ROLE = "document_embedding"


class MemoryOperationBindingDerivationError(ValueError):
    """Raised when closed, non-authorizing binding evidence is invalid."""


class MemoryOperationDependencyValidationError(ValueError):
    """Raised when one closed child-dependency plan is invalid."""


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRetentionInferenceDependency:
    caller_activation: ActivatedPluginManifestDigest
    provider: ActiveCapabilityProviderDescriptor
    provider_activation: ActivatedPluginManifestDigest
    provider_contract: ProviderContractSidecarResult
    authority_scope: ModelInferenceAuthorityScope
    binding_context: ModelInferenceProviderBindingContext
    _payload: Mapping[str, Any] = field(init=False, repr=False, compare=False)
    _digest: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if (
            type(self.caller_activation) is not ActivatedPluginManifestDigest
            or type(self.provider) is not ActiveCapabilityProviderDescriptor
            or type(self.provider_activation) is not ActivatedPluginManifestDigest
            or type(self.provider_contract) is not ProviderContractSidecarResult
            or type(self.authority_scope) is not ModelInferenceAuthorityScope
            or type(self.binding_context) is not ModelInferenceProviderBindingContext
        ):
            raise MemoryOperationDependencyValidationError(
                MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
            )
        try:
            verified_binding_digest = model_inference_binding_context_digest(self.binding_context)
        except TypeError, ValueError:
            raise MemoryOperationDependencyValidationError(
                MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
            ) from None
        primary = self.binding_context.primary
        if (
            type(primary) is not ModelInferenceProviderBindingContextBinding
            or any(
                type(binding) is not ModelInferenceProviderBindingContextBinding
                for binding in self.binding_context.bindings
            )
            or self.caller_activation.runtime_artifact_revision is None
            or self.provider.capability_name != MODEL_INFER_CAPABILITY_NAME
            or self.provider.risk_class is not RiskClass.HIGH
            or self.provider_activation.plugin_id != self.provider.provider_plugin_id
            or self.provider_activation.runtime_artifact_revision is None
            or self.provider_contract.provider_id != self.provider.provider_id
            or self.provider_contract.provider_plugin_id != self.provider.provider_plugin_id
            or self.provider_contract.capability_name != MODEL_INFER_CAPABILITY_NAME
            or self.provider_contract.activated_manifest_digest
            != self.provider_activation.manifest_digest
            or self.provider_contract.runtime_artifact_revision
            != self.provider_activation.runtime_artifact_revision
            or self.provider_contract.steward_plugin_id != MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID
            or (self.provider_contract.contract_id, self.provider_contract.contract_digest)
            not in (
                (MODEL_INFER_CONTRACT_ID, MODEL_INFER_CONTRACT_DIGEST),
                (MODEL_INFER_STRUCTURED_CONTRACT_ID, MODEL_INFER_STRUCTURED_CONTRACT_DIGEST),
            )
            or primary.role != MODEL_INFER_PRIMARY_PROVIDER_ROLE
            or primary.provider_id != self.provider.provider_id
            or primary.provider_plugin_id != self.provider.provider_plugin_id
            or primary.capability_name != MODEL_INFER_CAPABILITY_NAME
            or primary.risk_class != RiskClass.HIGH.value
            or self.binding_context.downstream_required
            or self.binding_context.execution_profile is not None
            or self.binding_context.downstream is not None
            or self.binding_context.bindings != (primary,)
            or self.binding_context.binding_digest != verified_binding_digest
            or self.authority_scope.payload["provider"]["provider_id"] != self.provider.provider_id
            or self.authority_scope.payload["provider"]["provider_plugin_id"]
            != self.provider.provider_plugin_id
            or not _has_exact_json_leaf_types(self.authority_scope.payload)
            or not _has_exact_json_leaf_types(
                {
                    "caller_plugin_id": self.caller_activation.plugin_id,
                    "caller_manifest_digest": self.caller_activation.manifest_digest,
                    "caller_runtime_artifact_revision": (
                        self.caller_activation.runtime_artifact_revision
                    ),
                    "provider_id": self.provider.provider_id,
                    "provider_plugin_id": self.provider.provider_plugin_id,
                    "capability_name": self.provider.capability_name,
                    "provider_activation_plugin_id": self.provider_activation.plugin_id,
                    "provider_manifest_digest": self.provider_activation.manifest_digest,
                    "provider_runtime_artifact_revision": (
                        self.provider_activation.runtime_artifact_revision
                    ),
                    "sidecar_provider_id": self.provider_contract.provider_id,
                    "sidecar_provider_plugin_id": self.provider_contract.provider_plugin_id,
                    "sidecar_capability_name": self.provider_contract.capability_name,
                    "sidecar_manifest_digest": (self.provider_contract.activated_manifest_digest),
                    "sidecar_runtime_artifact_revision": (
                        self.provider_contract.runtime_artifact_revision
                    ),
                    "sidecar_steward_plugin_id": self.provider_contract.steward_plugin_id,
                    "sidecar_contract_id": self.provider_contract.contract_id,
                    "sidecar_contract_digest": self.provider_contract.contract_digest,
                    "binding_digest": self.binding_context.binding_digest,
                    "primary_role": primary.role,
                    "primary_provider_id": primary.provider_id,
                    "primary_provider_plugin_id": primary.provider_plugin_id,
                    "primary_capability_name": primary.capability_name,
                    "primary_risk_class": primary.risk_class,
                }
            )
        ):
            raise MemoryOperationDependencyValidationError(
                MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
            )
        payload = freeze_json_like(
            {
                "schema_id": self.schema_id,
                "schema_version": MEMORY_OPERATION_DEPENDENCY_SCHEMA_VERSION,
                "role": MEMORY_RETENTION_INFERENCE_ROLE,
                "capability_name": MODEL_INFER_CAPABILITY_NAME,
                "caller": {
                    "plugin_id": self.caller_activation.plugin_id,
                    "activated_manifest_digest": self.caller_activation.manifest_digest,
                    "runtime_artifact_revision": (self.caller_activation.runtime_artifact_revision),
                },
                "provider": {
                    "provider_id": self.provider.provider_id,
                    "provider_plugin_id": self.provider.provider_plugin_id,
                    "risk_class": RiskClass.HIGH.value,
                    "activated_manifest_digest": self.provider_activation.manifest_digest,
                    "runtime_artifact_revision": (
                        self.provider_activation.runtime_artifact_revision
                    ),
                },
                "contract": {
                    "steward_plugin_id": self.provider_contract.steward_plugin_id,
                    "contract_id": self.provider_contract.contract_id,
                    "contract_digest": self.provider_contract.contract_digest,
                },
                "binding_digest": self.binding_context.binding_digest,
                "authority": {
                    "scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
                    "scope_digest": self.authority_scope.digest,
                },
            }
        )
        object.__setattr__(self, "_payload", payload)
        object.__setattr__(self, "_digest", scoped_authority_scope_digest(payload))

    @property
    def schema_id(self) -> str:
        return (
            MEMORY_RETENTION_STRUCTURED_INFERENCE_DEPENDENCY_SCHEMA_ID
            if self.provider_contract.contract_id == MODEL_INFER_STRUCTURED_CONTRACT_ID
            else MEMORY_RETENTION_INFERENCE_DEPENDENCY_SCHEMA_ID
        )

    @property
    def payload(self) -> Mapping[str, Any]:
        return self._payload

    @property
    def digest(self) -> str:
        return self._digest


@dataclass(frozen=True, slots=True, repr=False)
class MemoryQueryEmbeddingDependency:
    binding: ModelEmbeddingOperationBindingContext
    _authority_scope: ModelEmbeddingAuthorityScope = field(init=False, repr=False, compare=False)
    _payload: Mapping[str, Any] = field(init=False, repr=False, compare=False)
    _digest: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        _initialize_embedding_dependency(
            self,
            binding=self.binding,
            schema_id=MEMORY_QUERY_EMBEDDING_DEPENDENCY_SCHEMA_ID,
            role=MEMORY_QUERY_EMBEDDING_ROLE,
            purpose=MODEL_EMBED_QUERY_PURPOSE,
        )

    @property
    def authority_scope(self) -> ModelEmbeddingAuthorityScope:
        return self._authority_scope

    @property
    def payload(self) -> Mapping[str, Any]:
        return self._payload

    @property
    def digest(self) -> str:
        return self._digest


@dataclass(frozen=True, slots=True, repr=False)
class MemoryDocumentEmbeddingDependency:
    binding: ModelEmbeddingOperationBindingContext
    _authority_scope: ModelEmbeddingAuthorityScope = field(init=False, repr=False, compare=False)
    _payload: Mapping[str, Any] = field(init=False, repr=False, compare=False)
    _digest: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        _initialize_embedding_dependency(
            self,
            binding=self.binding,
            schema_id=MEMORY_DOCUMENT_EMBEDDING_DEPENDENCY_SCHEMA_ID,
            role=MEMORY_DOCUMENT_EMBEDDING_ROLE,
            purpose=MODEL_EMBED_DOCUMENT_PURPOSE,
        )

    @property
    def authority_scope(self) -> ModelEmbeddingAuthorityScope:
        return self._authority_scope

    @property
    def payload(self) -> Mapping[str, Any]:
        return self._payload

    @property
    def digest(self) -> str:
        return self._digest


@dataclass(frozen=True, slots=True, repr=False, init=False)
class MemoryDependencyProfile:
    dependency_id: str
    memory_capability_name: str
    owner_activation: ActivatedPluginManifestDigest = field(repr=False)
    retention_inference: MemoryRetentionInferenceDependency | None = field(repr=False)
    query_embedding: MemoryQueryEmbeddingDependency | None = field(repr=False)
    document_embedding: MemoryDocumentEmbeddingDependency | None = field(repr=False)
    desired_embedding_settings_revision: str | None
    _payload: Mapping[str, Any] = field(repr=False, compare=False)
    _digest: str = field(repr=False, compare=False)

    def __init__(self) -> None:
        raise TypeError("MemoryDependencyProfile requires an exact operation constructor.")

    @classmethod
    def for_observe(
        cls,
        dependency_id: str,
        owner_activation: ActivatedPluginManifestDigest,
        retention_inference: MemoryRetentionInferenceDependency | None = None,
        document_embedding: MemoryDocumentEmbeddingDependency | None = None,
        desired_embedding_settings_revision: str | None = None,
    ) -> MemoryDependencyProfile:
        if cls is not MemoryDependencyProfile:
            raise MemoryOperationDependencyValidationError(
                MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
            )
        return cls._create(
            dependency_id=dependency_id,
            memory_capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            owner_activation=owner_activation,
            retention_inference=retention_inference,
            query_embedding=None,
            document_embedding=document_embedding,
            desired_embedding_settings_revision=desired_embedding_settings_revision,
        )

    @classmethod
    def for_recall(
        cls,
        dependency_id: str,
        owner_activation: ActivatedPluginManifestDigest,
        query_embedding: MemoryQueryEmbeddingDependency | None = None,
    ) -> MemoryDependencyProfile:
        if cls is not MemoryDependencyProfile:
            raise MemoryOperationDependencyValidationError(
                MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
            )
        return cls._create(
            dependency_id=dependency_id,
            memory_capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            owner_activation=owner_activation,
            retention_inference=None,
            query_embedding=query_embedding,
            document_embedding=None,
            desired_embedding_settings_revision=None,
        )

    @classmethod
    def _create(
        cls,
        *,
        dependency_id: str,
        memory_capability_name: str,
        owner_activation: ActivatedPluginManifestDigest,
        retention_inference: MemoryRetentionInferenceDependency | None,
        query_embedding: MemoryQueryEmbeddingDependency | None,
        document_embedding: MemoryDocumentEmbeddingDependency | None,
        desired_embedding_settings_revision: str | None = None,
    ) -> MemoryDependencyProfile:
        if cls is not MemoryDependencyProfile:
            raise MemoryOperationDependencyValidationError(
                MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
            )
        try:
            validate_memory_operation_profile_id("dependency_id", dependency_id)
        except MemoryOperationProfileValidationError:
            raise MemoryOperationDependencyValidationError(
                MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
            ) from None
        try:
            validated_settings_revision = validate_plugin_settings_revision(
                desired_embedding_settings_revision
            )
        except PluginSettingsValidationError:
            raise MemoryOperationDependencyValidationError(
                MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
            ) from None
        if (
            type(owner_activation) is not ActivatedPluginManifestDigest
            or owner_activation.runtime_artifact_revision is None
            or not _has_exact_json_leaf_types(
                {
                    "plugin_id": owner_activation.plugin_id,
                    "manifest_digest": owner_activation.manifest_digest,
                    "runtime_artifact_revision": owner_activation.runtime_artifact_revision,
                }
            )
            or (
                retention_inference is not None
                and type(retention_inference) is not MemoryRetentionInferenceDependency
            )
            or (
                query_embedding is not None
                and type(query_embedding) is not MemoryQueryEmbeddingDependency
            )
            or (
                document_embedding is not None
                and type(document_embedding) is not MemoryDocumentEmbeddingDependency
            )
            or (
                desired_embedding_settings_revision is not None
                and (
                    type(desired_embedding_settings_revision) is not str
                    or validated_settings_revision is None
                )
            )
            or (
                memory_capability_name == MEMORY_OBSERVE_CAPABILITY_NAME
                and query_embedding is not None
            )
            or (
                memory_capability_name == MEMORY_RECALL_CAPABILITY_NAME
                and (
                    retention_inference is not None
                    or document_embedding is not None
                    or desired_embedding_settings_revision is not None
                )
            )
            or (desired_embedding_settings_revision is not None and document_embedding is None)
            or memory_capability_name
            not in (MEMORY_OBSERVE_CAPABILITY_NAME, MEMORY_RECALL_CAPABILITY_NAME)
        ):
            raise MemoryOperationDependencyValidationError(
                MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
            )
        for child in (query_embedding, document_embedding):
            if child is not None and (
                child.binding.caller_plugin_id != owner_activation.plugin_id
                or child.binding.caller_activated_manifest_digest
                != owner_activation.manifest_digest
            ):
                raise MemoryOperationDependencyValidationError(
                    MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
                )
        if (
            retention_inference is not None
            and retention_inference.caller_activation != owner_activation
        ):
            raise MemoryOperationDependencyValidationError(
                MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
            )

        instance = object.__new__(MemoryDependencyProfile)
        object.__setattr__(instance, "dependency_id", dependency_id)
        object.__setattr__(instance, "memory_capability_name", memory_capability_name)
        object.__setattr__(instance, "owner_activation", owner_activation)
        object.__setattr__(instance, "retention_inference", retention_inference)
        object.__setattr__(instance, "query_embedding", query_embedding)
        object.__setattr__(instance, "document_embedding", document_embedding)
        object.__setattr__(
            instance,
            "desired_embedding_settings_revision",
            validated_settings_revision,
        )
        payload_data: dict[str, Any] = {
            "schema_id": (
                MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_ID
                if validated_settings_revision is not None
                else MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID
            ),
            "schema_version": (
                MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_VERSION
                if validated_settings_revision is not None
                else MEMORY_OPERATION_PROFILE_SCHEMA_VERSION
            ),
            "dependency_id": dependency_id,
            "memory_capability_name": memory_capability_name,
            "owner": {
                "plugin_id": owner_activation.plugin_id,
                "activated_manifest_digest": owner_activation.manifest_digest,
                "runtime_artifact_revision": owner_activation.runtime_artifact_revision,
            },
            "retention_inference": _dependency_reference(
                MEMORY_RETENTION_INFERENCE_DEPENDENCY_SCHEMA_ID
                if retention_inference is None
                else retention_inference.schema_id,
                retention_inference,
            ),
            "query_embedding": _dependency_reference(
                MEMORY_QUERY_EMBEDDING_DEPENDENCY_SCHEMA_ID,
                query_embedding,
            ),
            "document_embedding": _dependency_reference(
                MEMORY_DOCUMENT_EMBEDDING_DEPENDENCY_SCHEMA_ID,
                document_embedding,
            ),
        }
        if validated_settings_revision is not None:
            payload_data["desired_embedding_settings_revision"] = validated_settings_revision
        payload = freeze_json_like(payload_data)
        object.__setattr__(instance, "_payload", payload)
        object.__setattr__(instance, "_digest", scoped_authority_scope_digest(payload))
        return instance

    @property
    def payload(self) -> Mapping[str, Any]:
        return self._payload

    @property
    def digest(self) -> str:
        return self._digest


def derive_memory_observe_binding(
    *,
    caller_activation: ActivatedPluginManifestDigest,
    provider: ActiveCapabilityProviderDescriptor,
    provider_activation: ActivatedPluginManifestDigest,
    provider_contract: ProviderContractSidecarResult,
    participant_ordinal: int,
    participant_required: bool,
    memory_scope: MemoryScopeProfile,
    recipient: MemoryRecipientProfile,
    downstream_flow: MemoryDownstreamFlowProfile,
    policy: MemoryPolicyProfile,
    limits: MemoryLimitsProfile,
    dependency: MemoryDependencyProfile,
) -> MemoryObserveBinding:
    """Seal one exact observe binding from closed host-authored profiles."""
    _require_exact_binding_evidence(
        caller_activation=caller_activation,
        provider=provider,
        provider_activation=provider_activation,
        provider_contract=provider_contract,
        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        contract_steward_plugin_id=MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MEMORY_OBSERVE_CONTRACT_ID,
        contract_digest=MEMORY_OBSERVE_CONTRACT_DIGEST,
        invalid_reason=MEMORY_OBSERVE_BINDING_INVALID_REASON,
    )
    _require_exact_profiles(
        memory_scope=memory_scope,
        recipient=recipient,
        downstream_flow=downstream_flow,
        policy=policy,
        limits=limits,
        dependency=dependency,
        memory_capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        provider_activation=provider_activation,
        invalid_reason=MEMORY_OBSERVE_BINDING_INVALID_REASON,
    )
    try:
        return MemoryObserveBinding.from_parts(
            caller_plugin_id=caller_activation.plugin_id,
            caller_activated_manifest_digest=caller_activation.manifest_digest,
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            provider_activated_manifest_digest=provider_activation.manifest_digest,
            provider_runtime_artifact_revision=provider_contract.runtime_artifact_revision,
            participant_ordinal=participant_ordinal,
            participant_required=participant_required,
            memory_scope_digest=_profile_digest(
                schema_id=MEMORY_SCOPE_PROFILE_SCHEMA_ID,
                identity_field="memory_scope_id",
                identity=memory_scope.memory_scope_id,
            ),
            recipient_digest=_profile_digest(
                schema_id=MEMORY_RECIPIENT_PROFILE_SCHEMA_ID,
                identity_field="recipient_id",
                identity=recipient.recipient_id,
            ),
            downstream_flow_digest=_profile_digest(
                schema_id=MEMORY_DOWNSTREAM_FLOW_PROFILE_SCHEMA_ID,
                identity_field="downstream_flow_id",
                identity=downstream_flow.downstream_flow_id,
            ),
            policy_digest=_profile_digest(
                schema_id=MEMORY_POLICY_PROFILE_SCHEMA_ID,
                identity_field="policy_id",
                identity=policy.policy_id,
            ),
            limits_digest=_profile_digest(
                schema_id=MEMORY_LIMITS_PROFILE_SCHEMA_ID,
                identity_field="limits_id",
                identity=limits.limits_id,
            ),
            dependency_digest=dependency.digest,
        )
    except MemoryOperationAuthorityValidationError:
        raise MemoryOperationBindingDerivationError(MEMORY_OBSERVE_BINDING_INVALID_REASON) from None


def derive_memory_recall_binding(
    *,
    caller_activation: ActivatedPluginManifestDigest,
    provider: ActiveCapabilityProviderDescriptor,
    provider_activation: ActivatedPluginManifestDigest,
    provider_contract: ProviderContractSidecarResult,
    participant_ordinal: int,
    participant_required: bool,
    memory_scope: MemoryScopeProfile,
    recipient: MemoryRecipientProfile,
    downstream_flow: MemoryDownstreamFlowProfile,
    policy: MemoryPolicyProfile,
    limits: MemoryLimitsProfile,
    dependency: MemoryDependencyProfile,
) -> MemoryRecallBinding:
    """Seal one exact recall binding from closed host-authored profiles."""
    _require_exact_binding_evidence(
        caller_activation=caller_activation,
        provider=provider,
        provider_activation=provider_activation,
        provider_contract=provider_contract,
        capability_name=MEMORY_RECALL_CAPABILITY_NAME,
        contract_steward_plugin_id=MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MEMORY_RECALL_CONTRACT_ID,
        contract_digest=MEMORY_RECALL_CONTRACT_DIGEST,
        invalid_reason=MEMORY_RECALL_BINDING_INVALID_REASON,
    )
    _require_exact_profiles(
        memory_scope=memory_scope,
        recipient=recipient,
        downstream_flow=downstream_flow,
        policy=policy,
        limits=limits,
        dependency=dependency,
        memory_capability_name=MEMORY_RECALL_CAPABILITY_NAME,
        provider_activation=provider_activation,
        invalid_reason=MEMORY_RECALL_BINDING_INVALID_REASON,
    )
    try:
        return MemoryRecallBinding.from_parts(
            caller_plugin_id=caller_activation.plugin_id,
            caller_activated_manifest_digest=caller_activation.manifest_digest,
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            provider_activated_manifest_digest=provider_activation.manifest_digest,
            provider_runtime_artifact_revision=provider_contract.runtime_artifact_revision,
            participant_ordinal=participant_ordinal,
            participant_required=participant_required,
            memory_scope_digest=_profile_digest(
                schema_id=MEMORY_SCOPE_PROFILE_SCHEMA_ID,
                identity_field="memory_scope_id",
                identity=memory_scope.memory_scope_id,
            ),
            recipient_digest=_profile_digest(
                schema_id=MEMORY_RECIPIENT_PROFILE_SCHEMA_ID,
                identity_field="recipient_id",
                identity=recipient.recipient_id,
            ),
            downstream_flow_digest=_profile_digest(
                schema_id=MEMORY_DOWNSTREAM_FLOW_PROFILE_SCHEMA_ID,
                identity_field="downstream_flow_id",
                identity=downstream_flow.downstream_flow_id,
            ),
            policy_digest=_profile_digest(
                schema_id=MEMORY_POLICY_PROFILE_SCHEMA_ID,
                identity_field="policy_id",
                identity=policy.policy_id,
            ),
            limits_digest=_profile_digest(
                schema_id=MEMORY_LIMITS_PROFILE_SCHEMA_ID,
                identity_field="limits_id",
                identity=limits.limits_id,
            ),
            dependency_digest=dependency.digest,
        )
    except MemoryOperationAuthorityValidationError:
        raise MemoryOperationBindingDerivationError(MEMORY_RECALL_BINDING_INVALID_REASON) from None


def _require_exact_binding_evidence(
    *,
    caller_activation: object,
    provider: object,
    provider_activation: object,
    provider_contract: object,
    capability_name: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    invalid_reason: str,
) -> None:
    if (
        type(caller_activation) is not ActivatedPluginManifestDigest
        or type(provider) is not ActiveCapabilityProviderDescriptor
        or type(provider_activation) is not ActivatedPluginManifestDigest
        or type(provider_contract) is not ProviderContractSidecarResult
    ):
        raise MemoryOperationBindingDerivationError(invalid_reason)
    if (
        provider.capability_name != capability_name
        or provider.risk_class is not RiskClass.HIGH
        or provider_activation.plugin_id != provider.provider_plugin_id
        or provider_activation.runtime_artifact_revision is None
        or provider_contract.provider_id != provider.provider_id
        or provider_contract.provider_plugin_id != provider.provider_plugin_id
        or provider_contract.capability_name != capability_name
        or provider_contract.activated_manifest_digest != provider_activation.manifest_digest
        or provider_contract.runtime_artifact_revision
        != provider_activation.runtime_artifact_revision
        or provider_contract.steward_plugin_id != contract_steward_plugin_id
        or provider_contract.contract_id != contract_id
        or provider_contract.contract_digest != contract_digest
    ):
        raise MemoryOperationBindingDerivationError(invalid_reason)


def _profile_digest(*, schema_id: str, identity_field: str, identity: str) -> str:
    return scoped_authority_scope_digest(
        {
            "schema_id": schema_id,
            "schema_version": MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
            identity_field: identity,
        }
    )


def _initialize_embedding_dependency(
    dependency: object,
    *,
    binding: object,
    schema_id: str,
    role: str,
    purpose: str,
) -> None:
    if type(binding) is not ModelEmbeddingOperationBindingContext or not _has_exact_json_leaf_types(
        binding.payload
    ):
        raise MemoryOperationDependencyValidationError(MEMORY_OPERATION_DEPENDENCY_INVALID_REASON)
    try:
        authority_scope = ModelEmbeddingAuthorityScope.from_parts(
            provider_id=binding.provider_id,
            provider_plugin_id=binding.provider_plugin_id,
            provider_class=binding.provider_class,
            model_id=binding.model_id,
            vector_space_digest=binding.vector_space_digest,
            data_egress_class=binding.data_egress_class,
            connection_type_id=binding.connection_type_id,
        )
    except ModelEmbeddingAuthorityValidationError, TypeError, ValueError:
        raise MemoryOperationDependencyValidationError(
            MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
        ) from None
    payload = freeze_json_like(
        {
            "schema_id": schema_id,
            "schema_version": MEMORY_OPERATION_DEPENDENCY_SCHEMA_VERSION,
            "role": role,
            "purpose": purpose,
            "binding_schema_id": MODEL_EMBED_BINDING_SCHEMA_ID,
            "binding_digest": binding.digest,
            "authority_scope_schema_id": MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
            "authority_scope_digest": authority_scope.digest,
        }
    )
    object.__setattr__(dependency, "_authority_scope", authority_scope)
    object.__setattr__(dependency, "_payload", payload)
    object.__setattr__(dependency, "_digest", scoped_authority_scope_digest(payload))


def _dependency_reference(schema_id: str, dependency: Any | None) -> Mapping[str, Any] | None:
    if dependency is None:
        return None
    return {"schema_id": schema_id, "digest": dependency.digest}


def _snapshot_memory_retention_inference_dependency(
    dependency: MemoryRetentionInferenceDependency | None,
) -> MemoryRetentionInferenceDependency | None:
    """Rematerialize one complete retention dependency graph."""

    if dependency is None:
        return None
    if type(dependency) is not MemoryRetentionInferenceDependency:
        raise MemoryOperationDependencyValidationError(MEMORY_OPERATION_DEPENDENCY_INVALID_REASON)
    try:
        caller_activation = ActivatedPluginManifestDigest(
            plugin_id=dependency.caller_activation.plugin_id,
            manifest_digest=dependency.caller_activation.manifest_digest,
            runtime_artifact_revision=(dependency.caller_activation.runtime_artifact_revision),
        )
        provider = ActiveCapabilityProviderDescriptor(
            provider_id=dependency.provider.provider_id,
            provider_plugin_id=dependency.provider.provider_plugin_id,
            capability_name=dependency.provider.capability_name,
            risk_class=dependency.provider.risk_class,
        )
        provider_activation = ActivatedPluginManifestDigest(
            plugin_id=dependency.provider_activation.plugin_id,
            manifest_digest=dependency.provider_activation.manifest_digest,
            runtime_artifact_revision=(dependency.provider_activation.runtime_artifact_revision),
        )
        provider_contract = ProviderContractSidecarResult(
            provider_id=dependency.provider_contract.provider_id,
            provider_plugin_id=dependency.provider_contract.provider_plugin_id,
            capability_name=dependency.provider_contract.capability_name,
            activated_manifest_digest=(dependency.provider_contract.activated_manifest_digest),
            runtime_artifact_revision=(dependency.provider_contract.runtime_artifact_revision),
            steward_plugin_id=dependency.provider_contract.steward_plugin_id,
            contract_id=dependency.provider_contract.contract_id,
            contract_digest=dependency.provider_contract.contract_digest,
        )
        authority_scope = ModelInferenceAuthorityScope.from_payload(
            dependency.authority_scope.payload
        )
        primary = _snapshot_model_inference_binding(dependency.binding_context.primary)
        downstream = (
            None
            if dependency.binding_context.downstream is None
            else _snapshot_model_inference_binding(dependency.binding_context.downstream)
        )
        binding_context = ModelInferenceProviderBindingContext(
            state=dependency.binding_context.state,
            downstream_required=dependency.binding_context.downstream_required,
            execution_profile=dependency.binding_context.execution_profile,
            binding_digest=dependency.binding_context.binding_digest,
            primary=primary,
            downstream=downstream,
            bindings=tuple(
                _snapshot_model_inference_binding(binding)
                for binding in dependency.binding_context.bindings
            ),
        )
        snapshot = MemoryRetentionInferenceDependency(
            caller_activation=caller_activation,
            provider=provider,
            provider_activation=provider_activation,
            provider_contract=provider_contract,
            authority_scope=authority_scope,
            binding_context=binding_context,
        )
    except Exception:
        raise MemoryOperationDependencyValidationError(
            MEMORY_OPERATION_DEPENDENCY_INVALID_REASON
        ) from None
    if (
        snapshot != dependency
        or snapshot.payload != dependency.payload
        or snapshot.digest != dependency.digest
    ):
        raise MemoryOperationDependencyValidationError(MEMORY_OPERATION_DEPENDENCY_INVALID_REASON)
    return snapshot


def _snapshot_model_inference_binding(
    binding: ModelInferenceProviderBindingContextBinding,
) -> ModelInferenceProviderBindingContextBinding:
    if type(binding) is not ModelInferenceProviderBindingContextBinding:
        raise MemoryOperationDependencyValidationError(MEMORY_OPERATION_DEPENDENCY_INVALID_REASON)
    return ModelInferenceProviderBindingContextBinding(
        role=binding.role,
        provider_id=binding.provider_id,
        provider_plugin_id=binding.provider_plugin_id,
        capability_name=binding.capability_name,
        risk_class=binding.risk_class,
    )


def _has_exact_json_leaf_types(value: Any) -> bool:
    if value is None:
        return True
    if type(value) in (str, int, bool):
        return True
    if isinstance(value, Mapping):
        return all(
            type(key) is str and _has_exact_json_leaf_types(item) for key, item in value.items()
        )
    if type(value) in (tuple, list):
        return all(_has_exact_json_leaf_types(item) for item in value)
    return False


def _require_exact_profiles(
    *,
    memory_scope: object,
    recipient: object,
    downstream_flow: object,
    policy: object,
    limits: object,
    dependency: object,
    memory_capability_name: str,
    provider_activation: ActivatedPluginManifestDigest,
    invalid_reason: str,
) -> None:
    exact_types = (
        (memory_scope, MemoryScopeProfile),
        (recipient, MemoryRecipientProfile),
        (downstream_flow, MemoryDownstreamFlowProfile),
        (policy, MemoryPolicyProfile),
        (limits, MemoryLimitsProfile),
        (dependency, MemoryDependencyProfile),
    )
    if (
        any(type(value) is not expected_type for value, expected_type in exact_types)
        or dependency.memory_capability_name != memory_capability_name
        or dependency.owner_activation != provider_activation
    ):
        raise MemoryOperationBindingDerivationError(invalid_reason)
