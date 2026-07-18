from __future__ import annotations

import inspect
import unittest
from collections.abc import Mapping
from dataclasses import FrozenInstanceError, fields, replace
from pathlib import Path

from branespace.app.services.memory_operations.bindings import (
    MEMORY_DOCUMENT_EMBEDDING_DEPENDENCY_SCHEMA_ID,
    MEMORY_OBSERVE_BINDING_INVALID_REASON,
    MEMORY_QUERY_EMBEDDING_DEPENDENCY_SCHEMA_ID,
    MEMORY_RECALL_BINDING_INVALID_REASON,
    MEMORY_RETENTION_INFERENCE_DEPENDENCY_SCHEMA_ID,
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryOperationBindingDerivationError,
    MemoryOperationDependencyValidationError,
    MemoryQueryEmbeddingDependency,
    MemoryRetentionInferenceDependency,
    derive_memory_observe_binding,
    derive_memory_recall_binding,
)
from branespace.app.services.memory_operations.dtos import (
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
)
from branespace.app.services.model_embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
)
from branespace.app.services.model_inference.bindings import (
    MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
    MODEL_INFER_PRIMARY_PROVIDER_ROLE,
    ModelInferenceProviderBindingContext,
    ModelInferenceProviderBindingContextBinding,
    model_inference_binding_context_digest,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
)
from branespace.kernel.domain.memory_operation_authority import (
    MemoryObserveBinding,
    MemoryRecallBinding,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]

_CALLER_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_PROVIDER_MANIFEST_DIGEST = "sha256:" + ("2" * 64)
_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("3" * 64)
_MODEL_CONTRACT_DIGEST = "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"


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


def _memory_owner_activation() -> ActivatedPluginManifestDigest:
    return ActivatedPluginManifestDigest(
        plugin_id="ai.branespace.memory.fixture",
        manifest_digest=_PROVIDER_MANIFEST_DIGEST,
        runtime_artifact_revision=_RUNTIME_ARTIFACT_REVISION,
    )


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


class MemoryOperationProfileTests(unittest.TestCase):
    def test_five_identity_profiles_have_fixed_domain_separated_closed_fields(self) -> None:
        cases = (
            (
                MemoryScopeProfile("agent.memory_scope.personal.v1"),
                MEMORY_SCOPE_PROFILE_SCHEMA_ID,
                "memory_scope_id",
                "agent.memory_scope.personal.v1",
            ),
            (
                MemoryRecipientProfile("agent.memory_recipient.engine.v1"),
                MEMORY_RECIPIENT_PROFILE_SCHEMA_ID,
                "recipient_id",
                "agent.memory_recipient.engine.v1",
            ),
            (
                MemoryDownstreamFlowProfile("agent.memory_flow.model.v1"),
                MEMORY_DOWNSTREAM_FLOW_PROFILE_SCHEMA_ID,
                "downstream_flow_id",
                "agent.memory_flow.model.v1",
            ),
            (
                MemoryPolicyProfile("agent.memory_policy.local_first.v1"),
                MEMORY_POLICY_PROFILE_SCHEMA_ID,
                "policy_id",
                "agent.memory_policy.local_first.v1",
            ),
            (
                MemoryLimitsProfile("agent.memory_limits.bounded.v1"),
                MEMORY_LIMITS_PROFILE_SCHEMA_ID,
                "limits_id",
                "agent.memory_limits.bounded.v1",
            ),
        )
        schema_ids = {schema_id for _, schema_id, _, _ in cases}

        self.assertEqual(MEMORY_OPERATION_PROFILE_SCHEMA_VERSION, 1)
        self.assertEqual(len(schema_ids | {MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID}), 6)
        for profile, schema_id, identity_field, identity in cases:
            with self.subTest(schema_id=schema_id):
                self.assertEqual(tuple(field.name for field in fields(profile)), (identity_field,))
                self.assertEqual(getattr(profile, identity_field), identity)
                self.assertFalse(hasattr(profile, "__dict__"))
                with self.assertRaises(FrozenInstanceError):
                    setattr(profile, identity_field, "agent.changed.v1")

    def test_profile_type_and_identity_both_participate_in_digest(self) -> None:
        shared_identity = "agent.memory_profile.shared.v1"
        scope_digest = scoped_authority_scope_digest(
            {
                "schema_id": MEMORY_SCOPE_PROFILE_SCHEMA_ID,
                "schema_version": MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
                "memory_scope_id": shared_identity,
            }
        )
        recipient_digest = scoped_authority_scope_digest(
            {
                "schema_id": MEMORY_RECIPIENT_PROFILE_SCHEMA_ID,
                "schema_version": MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
                "recipient_id": shared_identity,
            }
        )
        other_scope_digest = scoped_authority_scope_digest(
            {
                "schema_id": MEMORY_SCOPE_PROFILE_SCHEMA_ID,
                "schema_version": MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
                "memory_scope_id": "agent.memory_profile.other.v1",
            }
        )

        self.assertNotEqual(scope_digest, recipient_digest)
        self.assertNotEqual(scope_digest, other_scope_digest)
        self.assertRegex(scope_digest, r"^sha256:[0-9a-f]{64}$")

    def test_profile_ids_require_exact_builtin_bounded_canonical_identifiers(self) -> None:
        invalid_values = (
            _StringSubclass("agent.memory_scope.personal.v1"),
            "",
            "Agent.Memory.Scope.v1",
            "agent.memory-scope.v1",
            "agent.memory_scope.v1 ",
            "a" * 256,
            "agent.\ud800.v1",
            None,
            1,
        )
        constructors = (
            MemoryScopeProfile,
            MemoryRecipientProfile,
            MemoryDownstreamFlowProfile,
            MemoryPolicyProfile,
            MemoryLimitsProfile,
        )
        for constructor in constructors:
            for value in invalid_values:
                with (
                    self.subTest(constructor=constructor.__name__, value=repr(value)),
                    self.assertRaises(MemoryOperationProfileValidationError),
                ):
                    constructor(value)  # type: ignore[arg-type]

        self.assertEqual(len(("a" * 255).encode("utf-8")), 255)
        MemoryScopeProfile("a" * 255)

    def test_profile_field_names_are_closed_and_not_interchangeable(self) -> None:
        with self.assertRaises(TypeError):
            MemoryScopeProfile(recipient_id="agent.memory_recipient.engine.v1")  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            MemoryRecipientProfile(memory_scope_id="agent.memory_scope.personal.v1")  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            MemoryPolicyProfile(
                policy_id="agent.memory_policy.local_first.v1",
                extension={"prompt": "must-never-enter"},
            )  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            MemoryDependencyProfile()  # type: ignore[call-arg]


class MemoryOperationDependencyTests(unittest.TestCase):
    def test_dependency_constructors_accept_no_raw_child_digests_or_semantic_state(self) -> None:
        forbidden = {
            "authority_scope_digest",
            "binding_digest",
            "content",
            "content_hash",
            "deadline",
            "idempotency_key",
            "input",
            "invocation_id",
            "prompt",
            "query_embedding_digest",
            "text",
        }
        callables = (
            MemoryRetentionInferenceDependency,
            MemoryQueryEmbeddingDependency,
            MemoryDocumentEmbeddingDependency,
            MemoryDependencyProfile.for_observe,
            MemoryDependencyProfile.for_recall,
        )
        for constructor in callables:
            with self.subTest(constructor=constructor):
                self.assertEqual(
                    set(inspect.signature(constructor).parameters) & forbidden,
                    set(),
                )

    def test_retention_dependency_seals_exact_provider_contract_binding_and_scope(self) -> None:
        dependency = _retention_inference_dependency()

        self.assertEqual(
            dependency.payload,
            {
                "schema_id": MEMORY_RETENTION_INFERENCE_DEPENDENCY_SCHEMA_ID,
                "schema_version": 1,
                "role": "retention_inference",
                "capability_name": MODEL_INFER_CAPABILITY_NAME,
                "caller": {
                    "plugin_id": dependency.caller_activation.plugin_id,
                    "activated_manifest_digest": (dependency.caller_activation.manifest_digest),
                    "runtime_artifact_revision": (
                        dependency.caller_activation.runtime_artifact_revision
                    ),
                },
                "provider": {
                    "provider_id": dependency.provider.provider_id,
                    "provider_plugin_id": dependency.provider.provider_plugin_id,
                    "risk_class": RiskClass.HIGH.value,
                    "activated_manifest_digest": (dependency.provider_activation.manifest_digest),
                    "runtime_artifact_revision": (
                        dependency.provider_activation.runtime_artifact_revision
                    ),
                },
                "contract": {
                    "steward_plugin_id": "ai.branespace.core.models",
                    "contract_id": "model.infer.v1",
                    "contract_digest": _MODEL_CONTRACT_DIGEST,
                },
                "binding_digest": dependency.binding_context.binding_digest,
                "authority": {
                    "scope_schema_id": "model.infer.authority_scope.v1",
                    "scope_digest": dependency.authority_scope.digest,
                },
            },
        )
        changed = _retention_inference_dependency(provider_suffix="changed")
        self.assertNotEqual(dependency.digest, changed.digest)
        self.assertNotEqual(
            dependency.payload["binding_digest"],
            changed.payload["binding_digest"],
        )

    def test_retention_dependency_rejects_provider_contract_artifact_and_scope_drift(
        self,
    ) -> None:
        valid = _retention_inference_dependency()
        invalid_overrides = (
            {"provider": replace(valid.provider, risk_class=RiskClass.LOW)},
            {
                "provider_activation": replace(
                    valid.provider_activation,
                    runtime_artifact_revision="sha256:" + ("a" * 64),
                )
            },
            {
                "provider_contract": replace(
                    valid.provider_contract,
                    contract_digest="sha256:" + ("b" * 64),
                )
            },
            {
                "authority_scope": ModelInferenceAuthorityScope.from_parts(
                    provider_id="fixture.model.other",
                    provider_plugin_id=valid.provider.provider_plugin_id,
                    provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
                    model_id="fixture-retention-model",
                    data_egress_class=DATA_EGRESS_CLASS_NONE,
                    connection_type_id=None,
                )
            },
        )
        values = {
            "caller_activation": valid.caller_activation,
            "provider": valid.provider,
            "provider_activation": valid.provider_activation,
            "provider_contract": valid.provider_contract,
            "authority_scope": valid.authority_scope,
            "binding_context": valid.binding_context,
        }
        for override in invalid_overrides:
            with (
                self.subTest(override=override),
                self.assertRaisesRegex(
                    MemoryOperationDependencyValidationError,
                    r"^Memory operation dependency evidence is invalid\.$",
                ),
            ):
                MemoryRetentionInferenceDependency(**(values | override))

    def test_retention_dependency_rejects_forged_digest_and_composite_binding(self) -> None:
        valid = _retention_inference_dependency()
        values = {
            "caller_activation": valid.caller_activation,
            "provider": valid.provider,
            "provider_activation": valid.provider_activation,
            "provider_contract": valid.provider_contract,
            "authority_scope": valid.authority_scope,
            "binding_context": valid.binding_context,
        }
        forged_context = replace(
            valid.binding_context,
            binding_digest="sha256:" + ("a" * 64),
        )

        with self.assertRaisesRegex(
            MemoryOperationDependencyValidationError,
            r"^Memory operation dependency evidence is invalid\.$",
        ):
            MemoryRetentionInferenceDependency(**(values | {"binding_context": forged_context}))
        with self.assertRaisesRegex(
            MemoryOperationDependencyValidationError,
            r"^Memory operation dependency evidence is invalid\.$",
        ):
            _retention_inference_dependency(composite=True)

    def test_embedding_dependencies_derive_exact_scopes_and_separate_roles(self) -> None:
        owner = _binding_arguments(MEMORY_OBSERVE_CAPABILITY_NAME)["provider_activation"]
        assert type(owner) is ActivatedPluginManifestDigest
        binding = _embedding_binding(owner)

        query = MemoryQueryEmbeddingDependency(binding)
        document = MemoryDocumentEmbeddingDependency(binding)

        self.assertEqual(
            query.payload,
            {
                "schema_id": MEMORY_QUERY_EMBEDDING_DEPENDENCY_SCHEMA_ID,
                "schema_version": 1,
                "role": "query_embedding",
                "purpose": "retrieval_query",
                "binding_schema_id": "model.embed.binding.v1",
                "binding_digest": binding.digest,
                "authority_scope_schema_id": "model.embed.authority_scope.v1",
                "authority_scope_digest": query.authority_scope.digest,
            },
        )
        self.assertEqual(
            document.payload["schema_id"],
            MEMORY_DOCUMENT_EMBEDDING_DEPENDENCY_SCHEMA_ID,
        )
        self.assertEqual(document.payload["role"], "document_embedding")
        self.assertEqual(document.payload["purpose"], "retrieval_document")
        self.assertEqual(document.payload["binding_digest"], binding.digest)
        self.assertEqual(
            document.payload["authority_scope_digest"],
            document.authority_scope.digest,
        )
        self.assertNotEqual(query.digest, document.digest)
        self.assertEqual(
            query.authority_scope.payload["provider"]["provider_id"],
            binding.provider_id,
        )
        self.assertEqual(
            query.authority_scope.payload["vector_space"]["digest"],
            binding.vector_space_digest,
        )

    def test_dependency_profile_has_closed_null_bearing_observe_and_recall_shapes(self) -> None:
        observe_arguments = _binding_arguments(MEMORY_OBSERVE_CAPABILITY_NAME)
        observe_owner = observe_arguments["provider_activation"]
        assert type(observe_owner) is ActivatedPluginManifestDigest
        retention = _retention_inference_dependency()
        document = MemoryDocumentEmbeddingDependency(_embedding_binding(observe_owner))
        observe = MemoryDependencyProfile.for_observe(
            "agent.memory_dependencies.observe.v1",
            observe_owner,
            retention_inference=retention,
            document_embedding=document,
        )

        recall_arguments = _binding_arguments(MEMORY_RECALL_CAPABILITY_NAME)
        recall_owner = recall_arguments["provider_activation"]
        assert type(recall_owner) is ActivatedPluginManifestDigest
        query = MemoryQueryEmbeddingDependency(_embedding_binding(recall_owner))
        recall = MemoryDependencyProfile.for_recall(
            "agent.memory_dependencies.recall.v1",
            recall_owner,
            query_embedding=query,
        )

        self.assertEqual(
            set(observe.payload),
            {
                "schema_id",
                "schema_version",
                "dependency_id",
                "memory_capability_name",
                "owner",
                "retention_inference",
                "query_embedding",
                "document_embedding",
            },
        )
        self.assertEqual(observe.payload["schema_id"], MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID)
        self.assertEqual(
            observe.payload["memory_capability_name"],
            MEMORY_OBSERVE_CAPABILITY_NAME,
        )
        self.assertEqual(
            observe.payload["retention_inference"],
            {
                "schema_id": MEMORY_RETENTION_INFERENCE_DEPENDENCY_SCHEMA_ID,
                "digest": retention.digest,
            },
        )
        self.assertIsNone(observe.payload["query_embedding"])
        self.assertEqual(
            observe.payload["document_embedding"],
            {
                "schema_id": MEMORY_DOCUMENT_EMBEDDING_DEPENDENCY_SCHEMA_ID,
                "digest": document.digest,
            },
        )
        self.assertIsNone(recall.payload["retention_inference"])
        self.assertIsNone(recall.payload["document_embedding"])
        self.assertEqual(
            recall.payload["query_embedding"],
            {
                "schema_id": MEMORY_QUERY_EMBEDDING_DEPENDENCY_SCHEMA_ID,
                "digest": query.digest,
            },
        )
        self.assertNotEqual(observe.digest, recall.digest)
        forbidden_payload_fields = {
            "causal_exclusion",
            "causal_id",
            "content",
            "content_hash",
            "database_binding_digest",
            "deadline",
            "idempotency_key",
            "input",
            "invocation_id",
            "prompt",
            "request_id",
            "text",
        }
        for payload in (
            retention.payload,
            document.payload,
            query.payload,
            observe.payload,
            recall.payload,
        ):
            with self.subTest(schema_id=payload["schema_id"]):
                self.assertEqual(_nested_field_names(payload) & forbidden_payload_fields, set())

    def test_desired_embedding_settings_revision_uses_closed_v2_observe_shape(self) -> None:
        arguments = _binding_arguments(MEMORY_OBSERVE_CAPABILITY_NAME)
        owner = arguments["provider_activation"]
        assert type(owner) is ActivatedPluginManifestDigest
        document = MemoryDocumentEmbeddingDependency(_embedding_binding(owner))
        revision = "settings:event-42"

        dependency = MemoryDependencyProfile.for_observe(
            "agent.memory_dependencies.first_generation.v1",
            owner,
            document_embedding=document,
            desired_embedding_settings_revision=revision,
        )

        expected_payload = {
            "schema_id": MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_ID,
            "schema_version": MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_VERSION,
            "dependency_id": "agent.memory_dependencies.first_generation.v1",
            "memory_capability_name": MEMORY_OBSERVE_CAPABILITY_NAME,
            "owner": {
                "plugin_id": owner.plugin_id,
                "activated_manifest_digest": owner.manifest_digest,
                "runtime_artifact_revision": owner.runtime_artifact_revision,
            },
            "retention_inference": None,
            "query_embedding": None,
            "document_embedding": {
                "schema_id": MEMORY_DOCUMENT_EMBEDDING_DEPENDENCY_SCHEMA_ID,
                "digest": document.digest,
            },
            "desired_embedding_settings_revision": revision,
        }
        self.assertEqual(dependency.payload, expected_payload)
        self.assertEqual(dependency.digest, scoped_authority_scope_digest(expected_payload))
        self.assertEqual(dependency.desired_embedding_settings_revision, revision)

    def test_desired_embedding_settings_revision_changes_dependency_and_outer_binding(self) -> None:
        arguments = _binding_arguments(MEMORY_OBSERVE_CAPABILITY_NAME)
        owner = arguments["provider_activation"]
        assert type(owner) is ActivatedPluginManifestDigest
        document = MemoryDocumentEmbeddingDependency(_embedding_binding(owner))

        first_dependency = MemoryDependencyProfile.for_observe(
            "agent.memory_dependencies.first_generation.v1",
            owner,
            document_embedding=document,
            desired_embedding_settings_revision="settings:event-1",
        )
        second_dependency = MemoryDependencyProfile.for_observe(
            "agent.memory_dependencies.first_generation.v1",
            owner,
            document_embedding=document,
            desired_embedding_settings_revision="settings:event-2",
        )
        first_binding = derive_memory_observe_binding(  # type: ignore[arg-type]
            **(arguments | {"dependency": first_dependency})
        )
        second_binding = derive_memory_observe_binding(  # type: ignore[arg-type]
            **(arguments | {"dependency": second_dependency})
        )

        self.assertNotEqual(first_dependency.digest, second_dependency.digest)
        self.assertNotEqual(
            first_binding.payload["dependency_digest"], second_binding.payload["dependency_digest"]
        )
        self.assertNotEqual(first_binding.digest, second_binding.digest)

    def test_revision_free_observe_retains_v1_payload_and_digest_shape(self) -> None:
        arguments = _binding_arguments(MEMORY_OBSERVE_CAPABILITY_NAME)
        owner = arguments["provider_activation"]
        assert type(owner) is ActivatedPluginManifestDigest
        document = MemoryDocumentEmbeddingDependency(_embedding_binding(owner))

        dependency = MemoryDependencyProfile.for_observe(
            "agent.memory_dependencies.active_generation.v1",
            owner,
            document_embedding=document,
        )
        explicit_none = MemoryDependencyProfile.for_observe(
            "agent.memory_dependencies.active_generation.v1",
            owner,
            document_embedding=document,
            desired_embedding_settings_revision=None,
        )

        expected_payload = {
            "schema_id": MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID,
            "schema_version": MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
            "dependency_id": "agent.memory_dependencies.active_generation.v1",
            "memory_capability_name": MEMORY_OBSERVE_CAPABILITY_NAME,
            "owner": {
                "plugin_id": owner.plugin_id,
                "activated_manifest_digest": owner.manifest_digest,
                "runtime_artifact_revision": owner.runtime_artifact_revision,
            },
            "retention_inference": None,
            "query_embedding": None,
            "document_embedding": {
                "schema_id": MEMORY_DOCUMENT_EMBEDDING_DEPENDENCY_SCHEMA_ID,
                "digest": document.digest,
            },
        }
        self.assertEqual(dependency.payload, expected_payload)
        self.assertEqual(dependency.digest, scoped_authority_scope_digest(expected_payload))
        self.assertEqual(explicit_none.payload, dependency.payload)
        self.assertEqual(explicit_none.digest, dependency.digest)

    def test_desired_embedding_settings_revision_validation_is_operation_closed(self) -> None:
        arguments = _binding_arguments(MEMORY_OBSERVE_CAPABILITY_NAME)
        owner = arguments["provider_activation"]
        assert type(owner) is ActivatedPluginManifestDigest
        document = MemoryDocumentEmbeddingDependency(_embedding_binding(owner))

        for invalid_revision in (
            _StringSubclass("settings:event-1"),
            "",
            " padded",
            "x" * 256,
            "\ud800",
        ):
            with (
                self.subTest(revision=repr(invalid_revision)),
                self.assertRaises(MemoryOperationDependencyValidationError),
            ):
                MemoryDependencyProfile.for_observe(
                    "agent.memory_dependencies.first_generation.v1",
                    owner,
                    document_embedding=document,
                    desired_embedding_settings_revision=invalid_revision,
                )

        with self.assertRaises(MemoryOperationDependencyValidationError):
            MemoryDependencyProfile.for_observe(
                "agent.memory_dependencies.first_generation.v1",
                owner,
                desired_embedding_settings_revision="settings:event-1",
            )
        with self.assertRaises(MemoryOperationDependencyValidationError):
            MemoryDependencyProfile._create(
                dependency_id="agent.memory_dependencies.invalid_recall.v1",
                memory_capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                owner_activation=owner,
                retention_inference=None,
                query_embedding=None,
                document_embedding=document,
                desired_embedding_settings_revision="settings:event-1",
            )

    def test_all_none_dependencies_are_valid_but_matrix_and_owner_are_closed(self) -> None:
        observe_arguments = _binding_arguments(MEMORY_OBSERVE_CAPABILITY_NAME)
        owner = observe_arguments["provider_activation"]
        assert type(owner) is ActivatedPluginManifestDigest
        observe = MemoryDependencyProfile.for_observe(
            "agent.memory_dependencies.model_free.v1",
            owner,
        )
        self.assertIsNone(observe.retention_inference)
        self.assertIsNone(observe.query_embedding)
        self.assertIsNone(observe.document_embedding)

        for invalid_dependency_id in (
            _StringSubclass("agent.memory.dependencies.model_free.v1"),
            "Agent.memory.dependencies.model_free.v1",
            "a" * 256,
        ):
            with self.assertRaises(MemoryOperationDependencyValidationError):
                MemoryDependencyProfile.for_observe(
                    invalid_dependency_id,  # type: ignore[arg-type]
                    owner,
                )
        with self.assertRaises(MemoryOperationDependencyValidationError):
            _MemoryDependencyProfileSubclass.for_observe(
                "agent.memory.dependencies.subclass.v1",
                owner,
            )

        query = MemoryQueryEmbeddingDependency(_embedding_binding(owner))
        with self.assertRaises(TypeError):
            MemoryDependencyProfile.for_observe(
                "agent.memory_dependencies.invalid.v1",
                owner,
                query_embedding=query,
            )  # type: ignore[call-arg]
        with self.assertRaises(MemoryOperationDependencyValidationError):
            MemoryDependencyProfile._create(
                dependency_id="agent.memory_dependencies.invalid.v1",
                memory_capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                owner_activation=owner,
                retention_inference=None,
                query_embedding=query,
                document_embedding=None,
            )
        with self.assertRaises(MemoryOperationDependencyValidationError):
            MemoryDependencyProfile._create(
                dependency_id="agent.memory.dependencies.invalid.v1",
                memory_capability_name="memory.other",
                owner_activation=owner,
                retention_inference=None,
                query_embedding=None,
                document_embedding=None,
            )
        with self.assertRaises(MemoryOperationDependencyValidationError):
            MemoryDependencyProfile.for_observe(
                "agent.memory.dependencies.invalid.v1",
                replace(owner, runtime_artifact_revision=None),
            )
        other_owner = replace(owner, plugin_id="ai.branespace.memory.other")
        document = MemoryDocumentEmbeddingDependency(_embedding_binding(owner))
        with self.assertRaises(MemoryOperationDependencyValidationError):
            MemoryDependencyProfile.for_observe(
                "agent.memory.dependencies.invalid_owner.v1",
                other_owner,
                document_embedding=document,
            )
        retention = _retention_inference_dependency(caller_activation=owner)
        with self.assertRaises(MemoryOperationDependencyValidationError):
            MemoryDependencyProfile.for_observe(
                "agent.memory.dependencies.invalid_retention_owner.v1",
                other_owner,
                retention_inference=retention,
            )

        retention_subclass = _MemoryRetentionInferenceDependencySubclass(
            caller_activation=retention.caller_activation,
            provider=retention.provider,
            provider_activation=retention.provider_activation,
            provider_contract=retention.provider_contract,
            authority_scope=retention.authority_scope,
            binding_context=retention.binding_context,
        )
        query_subclass = _MemoryQueryEmbeddingDependencySubclass(
            _embedding_binding(owner, suffix="subclass")
        )
        with self.assertRaises(MemoryOperationDependencyValidationError):
            MemoryDependencyProfile.for_observe(
                "agent.memory.dependencies.subclass.v1",
                owner,
                retention_inference=retention_subclass,
            )
        with self.assertRaises(MemoryOperationDependencyValidationError):
            MemoryDependencyProfile.for_recall(
                "agent.memory.dependencies.subclass.v1",
                owner,
                query_embedding=query_subclass,
            )


class MemoryOperationBindingDerivationTests(unittest.TestCase):
    def test_observe_and_recall_bindings_are_exact_and_derive_all_six_digests(self) -> None:
        observe_arguments = _binding_arguments(MEMORY_OBSERVE_CAPABILITY_NAME)
        recall_arguments = _binding_arguments(MEMORY_RECALL_CAPABILITY_NAME)
        profiles = {
            key: value
            for key, value in observe_arguments.items()
            if key
            in {
                "memory_scope",
                "recipient",
                "downstream_flow",
                "policy",
                "limits",
                "dependency",
            }
        }

        observe = derive_memory_observe_binding(  # type: ignore[arg-type]
            **observe_arguments
        )
        recall = derive_memory_recall_binding(**recall_arguments)  # type: ignore[arg-type]

        self.assertIs(type(observe), MemoryObserveBinding)
        self.assertIs(type(recall), MemoryRecallBinding)
        self.assertNotEqual(observe.digest, recall.digest)
        expected_digests = {
            "memory_scope_digest": scoped_authority_scope_digest(
                {
                    "schema_id": MEMORY_SCOPE_PROFILE_SCHEMA_ID,
                    "schema_version": 1,
                    "memory_scope_id": profiles["memory_scope"].memory_scope_id,
                }
            ),
            "recipient_digest": scoped_authority_scope_digest(
                {
                    "schema_id": MEMORY_RECIPIENT_PROFILE_SCHEMA_ID,
                    "schema_version": 1,
                    "recipient_id": profiles["recipient"].recipient_id,
                }
            ),
            "downstream_flow_digest": scoped_authority_scope_digest(
                {
                    "schema_id": MEMORY_DOWNSTREAM_FLOW_PROFILE_SCHEMA_ID,
                    "schema_version": 1,
                    "downstream_flow_id": profiles["downstream_flow"].downstream_flow_id,
                }
            ),
            "policy_digest": scoped_authority_scope_digest(
                {
                    "schema_id": MEMORY_POLICY_PROFILE_SCHEMA_ID,
                    "schema_version": 1,
                    "policy_id": profiles["policy"].policy_id,
                }
            ),
            "limits_digest": scoped_authority_scope_digest(
                {
                    "schema_id": MEMORY_LIMITS_PROFILE_SCHEMA_ID,
                    "schema_version": 1,
                    "limits_id": profiles["limits"].limits_id,
                }
            ),
        }
        for field_name, digest in expected_digests.items():
            with self.subTest(field_name=field_name):
                self.assertEqual(observe.payload[field_name], digest)
                self.assertEqual(recall.payload[field_name], digest)
        self.assertEqual(
            observe.payload["dependency_digest"],
            observe_arguments["dependency"].digest,
        )
        self.assertEqual(
            recall.payload["dependency_digest"],
            recall_arguments["dependency"].digest,
        )

    def test_outer_binding_requires_dependency_operation_owner_and_artifact_match(self) -> None:
        arguments = _binding_arguments(MEMORY_OBSERVE_CAPABILITY_NAME)
        owner = arguments["provider_activation"]
        assert type(owner) is ActivatedPluginManifestDigest
        wrong_operation = MemoryDependencyProfile.for_recall(
            "agent.memory.dependencies.wrong_operation.v1",
            owner,
        )
        drifted_owner = replace(
            owner,
            runtime_artifact_revision="sha256:" + ("a" * 64),
        )
        wrong_artifact = MemoryDependencyProfile.for_observe(
            "agent.memory.dependencies.wrong_artifact.v1",
            drifted_owner,
        )

        for dependency in (wrong_operation, wrong_artifact):
            with self.assertRaisesRegex(
                MemoryOperationBindingDerivationError,
                r"^Memory observe binding evidence is invalid\.$",
            ):
                derive_memory_observe_binding(  # type: ignore[arg-type]
                    **(arguments | {"dependency": dependency})
                )

    def test_child_dependency_change_invalidates_memory_binding_digest(self) -> None:
        arguments = _binding_arguments(MEMORY_OBSERVE_CAPABILITY_NAME)
        owner = arguments["provider_activation"]
        assert type(owner) is ActivatedPluginManifestDigest
        first_dependency = MemoryDependencyProfile.for_observe(
            "agent.memory.dependencies.vector.v1",
            owner,
            document_embedding=MemoryDocumentEmbeddingDependency(
                _embedding_binding(owner, suffix="one")
            ),
        )
        second_dependency = MemoryDependencyProfile.for_observe(
            "agent.memory.dependencies.vector.v1",
            owner,
            document_embedding=MemoryDocumentEmbeddingDependency(
                _embedding_binding(owner, suffix="two")
            ),
        )

        first = derive_memory_observe_binding(  # type: ignore[arg-type]
            **(arguments | {"dependency": first_dependency})
        )
        second = derive_memory_observe_binding(  # type: ignore[arg-type]
            **(arguments | {"dependency": second_dependency})
        )

        self.assertNotEqual(first_dependency.digest, second_dependency.digest)
        self.assertNotEqual(
            first.payload["dependency_digest"],
            second.payload["dependency_digest"],
        )
        self.assertNotEqual(first.digest, second.digest)

    def test_derive_functions_reject_profile_type_swaps_and_subclasses(self) -> None:
        wrong_profiles = (
            {"memory_scope": MemoryRecipientProfile("agent.memory_scope.personal.v1")},
            {"recipient": MemoryScopeProfile("agent.memory_recipient.engine.v1")},
            {"downstream_flow": MemoryPolicyProfile("agent.memory_flow.model.v1")},
            {"policy": MemoryLimitsProfile("agent.memory_policy.local_first.v1")},
            {"limits": MemoryPolicyProfile("agent.memory_limits.bounded.v1")},
            {"dependency": MemoryDownstreamFlowProfile("agent.memory_dependencies.default.v1")},
            {"memory_scope": _MemoryScopeProfileSubclass("agent.memory_scope.personal.v1")},
        )
        for derive, capability_name, reason in (
            (
                derive_memory_observe_binding,
                MEMORY_OBSERVE_CAPABILITY_NAME,
                MEMORY_OBSERVE_BINDING_INVALID_REASON,
            ),
            (
                derive_memory_recall_binding,
                MEMORY_RECALL_CAPABILITY_NAME,
                MEMORY_RECALL_BINDING_INVALID_REASON,
            ),
        ):
            for override in wrong_profiles:
                arguments = _binding_arguments(capability_name) | override
                with (
                    self.subTest(derive=derive.__name__, override=override),
                    self.assertRaisesRegex(
                        MemoryOperationBindingDerivationError,
                        f"^{reason.replace('.', r'\.')}$",
                    ),
                ):
                    derive(**arguments)  # type: ignore[arg-type]

    def test_derive_functions_accept_no_raw_profile_digests_or_request_state(self) -> None:
        forbidden_parameters = {
            "caller_plugin_id",
            "caller_activated_manifest_digest",
            "provider_id",
            "provider_plugin_id",
            "provider_activated_manifest_digest",
            "provider_runtime_artifact_revision",
            "memory_scope_digest",
            "recipient_digest",
            "downstream_flow_digest",
            "policy_digest",
            "limits_digest",
            "dependency_digest",
            "prompt",
            "input",
            "input_text",
            "content",
            "content_hash",
            "operation_id",
            "invocation_id",
            "causal_id",
            "causal_exclusion",
            "idempotency_key",
            "deadline",
            "request_metadata",
            "context",
            "extensions",
        }
        expected_profile_parameters = {
            "caller_activation",
            "provider",
            "provider_activation",
            "provider_contract",
            "memory_scope",
            "recipient",
            "downstream_flow",
            "policy",
            "limits",
            "dependency",
        }
        for derive, capability_name in (
            (derive_memory_observe_binding, MEMORY_OBSERVE_CAPABILITY_NAME),
            (derive_memory_recall_binding, MEMORY_RECALL_CAPABILITY_NAME),
        ):
            parameter_names = set(inspect.signature(derive).parameters)
            with self.subTest(derive=derive.__name__):
                self.assertEqual(parameter_names & forbidden_parameters, set())
                self.assertEqual(
                    expected_profile_parameters - parameter_names,
                    set(),
                )
                with self.assertRaises(TypeError):
                    derive(
                        **_binding_arguments(capability_name),
                        content_hash="sha256:" + ("f" * 64),
                    )

    def test_invalid_non_authorizing_evidence_is_reduced_to_fixed_reason(self) -> None:
        for derive, capability_name, reason in (
            (
                derive_memory_observe_binding,
                MEMORY_OBSERVE_CAPABILITY_NAME,
                MEMORY_OBSERVE_BINDING_INVALID_REASON,
            ),
            (
                derive_memory_recall_binding,
                MEMORY_RECALL_CAPABILITY_NAME,
                MEMORY_RECALL_BINDING_INVALID_REASON,
            ),
        ):
            arguments = _binding_arguments(capability_name)
            caller_activation = arguments["caller_activation"]
            provider = arguments["provider"]
            provider_activation = arguments["provider_activation"]
            provider_contract = arguments["provider_contract"]
            assert type(caller_activation) is ActivatedPluginManifestDigest
            assert type(provider) is ActiveCapabilityProviderDescriptor
            assert type(provider_activation) is ActivatedPluginManifestDigest
            assert type(provider_contract) is ProviderContractSidecarResult
            for override in (
                {
                    "caller_activation": _ActivatedPluginManifestDigestSubclass(
                        plugin_id=caller_activation.plugin_id,
                        manifest_digest=caller_activation.manifest_digest,
                    )
                },
                {
                    "provider": _ActiveCapabilityProviderDescriptorSubclass(
                        provider_id=provider.provider_id,
                        provider_plugin_id=provider.provider_plugin_id,
                        capability_name=provider.capability_name,
                        risk_class=provider.risk_class,
                    )
                },
                {
                    "provider_activation": _ActivatedPluginManifestDigestSubclass(
                        plugin_id=provider_activation.plugin_id,
                        manifest_digest=provider_activation.manifest_digest,
                        runtime_artifact_revision=(provider_activation.runtime_artifact_revision),
                    )
                },
                {
                    "provider_contract": _ProviderContractSidecarResultSubclass(
                        provider_id=provider_contract.provider_id,
                        provider_plugin_id=provider_contract.provider_plugin_id,
                        capability_name=provider_contract.capability_name,
                        activated_manifest_digest=(provider_contract.activated_manifest_digest),
                        runtime_artifact_revision=(provider_contract.runtime_artifact_revision),
                        steward_plugin_id=provider_contract.steward_plugin_id,
                        contract_id=provider_contract.contract_id,
                        contract_digest=provider_contract.contract_digest,
                    )
                },
                {
                    "provider": replace(
                        provider,
                        risk_class=RiskClass.LOW,
                    )
                },
                {
                    "provider_activation": replace(
                        provider_activation,
                        runtime_artifact_revision="sha256:" + ("a" * 64),
                    )
                },
                {
                    "provider_contract": replace(
                        provider_contract,
                        contract_digest="sha256:" + ("b" * 64),
                    )
                },
                {"participant_ordinal": True},
            ):
                with (
                    self.subTest(derive=derive.__name__, override=override),
                    self.assertRaisesRegex(
                        MemoryOperationBindingDerivationError,
                        f"^{reason.replace('.', r'\.')}$",
                    ),
                ):
                    derive(**(arguments | override))  # type: ignore[arg-type]

    def test_app_binding_constructors_have_one_production_derivation_seam(self) -> None:
        production_sources = tuple((PROJECT_ROOT / "branespace" / "app").rglob("*.py"))
        for constructor_name in (
            "MemoryObserveBinding.from_parts(",
            "MemoryRecallBinding.from_parts(",
        ):
            occurrences = [
                path.relative_to(PROJECT_ROOT).as_posix()
                for path in production_sources
                if constructor_name in path.read_text(encoding="utf-8")
            ]
            with self.subTest(constructor_name=constructor_name):
                self.assertEqual(
                    occurrences,
                    ["branespace/app/services/memory_operations/bindings.py"],
                )


if __name__ == "__main__":
    unittest.main()
