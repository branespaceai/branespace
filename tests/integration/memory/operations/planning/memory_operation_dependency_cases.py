from __future__ import annotations

import inspect
from dataclasses import replace

from branespace.app.services.extensions.runtime import ActivatedPluginManifestDigest
from branespace.app.services.memory.operation_contracts.bindings import (
    MEMORY_DOCUMENT_EMBEDDING_DEPENDENCY_SCHEMA_ID,
    MEMORY_QUERY_EMBEDDING_DEPENDENCY_SCHEMA_ID,
    MEMORY_RETENTION_INFERENCE_DEPENDENCY_SCHEMA_ID,
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryOperationDependencyValidationError,
    MemoryQueryEmbeddingDependency,
    MemoryRetentionInferenceDependency,
    derive_memory_observe_binding,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID,
    MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_ID,
    MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_VERSION,
    MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)
from tests.support.memory.operations.operation_bindings import (
    _MODEL_CONTRACT_DIGEST,
    _retention_inference_dependency,
)

from .memory_operation_binding_support import (
    _binding_arguments,
    _embedding_binding,
    _MemoryDependencyProfileSubclass,
    _MemoryQueryEmbeddingDependencySubclass,
    _MemoryRetentionInferenceDependencySubclass,
    _nested_field_names,
    _StringSubclass,
)


class _MemoryOperationDependencyCases:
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
