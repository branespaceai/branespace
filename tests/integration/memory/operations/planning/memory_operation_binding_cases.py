from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError, fields, replace

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MEMORY_OBSERVE_BINDING_INVALID_REASON,
    MEMORY_RECALL_BINDING_INVALID_REASON,
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryOperationBindingDerivationError,
    derive_memory_observe_binding,
    derive_memory_recall_binding,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID,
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
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveBinding,
    MemoryRecallBinding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

from .memory_operation_binding_support import (
    _ActivatedPluginManifestDigestSubclass,
    _ActiveCapabilityProviderDescriptorSubclass,
    _binding_arguments,
    _embedding_binding,
    _MemoryScopeProfileSubclass,
    _ProviderContractSidecarResultSubclass,
    _StringSubclass,
)


class _MemoryOperationProfileCases:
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


class _MemoryOperationBindingDerivationCases:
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
                    ["branespace/app/services/memory/operation_contracts/bindings.py"],
                )
