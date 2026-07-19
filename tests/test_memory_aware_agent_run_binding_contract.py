from __future__ import annotations

import hashlib
import inspect
import json
import unittest
from dataclasses import FrozenInstanceError
from typing import Any

from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
    AGENT_RUN_AGENT_PROVIDER_CLASS,
)
from branespace.kernel.domain.json_values import to_json_compatible
from branespace.kernel.domain.memory_aware_agent_runs import (
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_FIELDS,
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_BINDING_FIELDS,
    AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
    AgentRunMemoryAwareContractValidationError,
    agent_run_memory_aware_authority_scope_digest,
    agent_run_memory_aware_binding_digest,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
    validate_agent_run_memory_aware_authority_scope_payload,
    validate_agent_run_memory_aware_binding_payload,
)
from branespace.kernel.domain.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)

_AGENT_PROVIDER_ID = "ai.example.agent.memory_aware"
_AGENT_PLUGIN_ID = "ai.example.agent"
_MODEL_PROVIDER_ID = "ai.example.model.terminal"
_MODEL_PLUGIN_ID = "ai.example.model"
_MODEL_ID = "fixture:model-v1"

_AGENT_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_AGENT_ARTIFACT_REVISION = "sha256:" + ("2" * 64)
_MODEL_MANIFEST_DIGEST = "sha256:" + ("3" * 64)
_MODEL_ARTIFACT_REVISION = "sha256:" + ("4" * 64)
_RUNTIME_REQUIREMENT_DIGEST = "sha256:" + ("5" * 64)

_ZERO_BINDING_DIGEST = "sha256:ebf45309a43ac2252f07379a0f88e04916f7b521288985c1ccda9ae4bddbd00c"
_ZERO_AUTHORITY_DIGEST = "sha256:3c2e2f11fd3200bf8726f029339391af552fb68874dbc8fb2bb899149b3889db"
_ONE_BINDING_DIGEST = "sha256:30c9cd5ca1f701d917a12c66efe95ab2f9463c26702636760cd25bcacea0afc2"
_ONE_AUTHORITY_DIGEST = "sha256:e6540bf24e41cedf6a16393a2541e62051d29eafa6193ce292cbc6ce2879e0b2"
_MANY_BINDING_DIGEST = "sha256:80fb916b52e4c2996c05af2640d84034ffc93d266ece5d12f0b6ab39587b2982"
_MANY_AUTHORITY_DIGEST = "sha256:784fe8cfdf9b76a219ede31c607bc5a83b957094d3587658037bbfc16510fea3"


class _StringSubclass(str):
    pass


class _IntSubclass(int):
    pass


class _ListSubclass(list[Any]):
    pass


class _DictSubclass(dict[str, Any]):
    pass


class MemoryAwareAgentRunBindingShapeTests(unittest.TestCase):
    def test_zero_participant_binding_has_exact_closed_shape(self) -> None:
        binding = _binding()

        self.assertEqual(set(binding.payload), AGENT_RUN_MEMORY_AWARE_BINDING_FIELDS)
        self.assertEqual(
            binding.payload["schema_id"],
            AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
        )
        self.assertEqual(
            binding.payload["execution_profile"],
            AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
        )
        self.assertEqual(
            set(binding.payload["agent_provider"]),
            {
                "role",
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "risk_class",
                "activated_manifest_digest",
                "runtime_artifact_revision",
            },
        )
        self.assertEqual(
            set(binding.payload["model_provider"]),
            {
                "role",
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "risk_class",
                "activated_manifest_digest",
                "runtime_artifact_revision",
                "provider_class",
                "data_egress_class",
                "connection_type_id",
            },
        )
        self.assertEqual(binding.payload["memory_recall_providers"], [])
        self.assertEqual(binding.payload["memory_observe_providers"], [])
        self.assertEqual(AgentRunMemoryAwareBinding.from_payload(binding.payload), binding)

    def test_memory_entries_are_derived_from_complete_typed_bindings(self) -> None:
        recall = _recall_binding(ordinal=0, required=False)
        observe = _observe_binding(ordinal=0, required=True)
        binding = _binding(
            recall_bindings=(recall,),
            observe_bindings=(observe,),
        )

        recall_entry = binding.payload["memory_recall_providers"][0]
        observe_entry = binding.payload["memory_observe_providers"][0]
        self.assertEqual(
            set(recall_entry),
            {
                "role",
                "binding",
                "binding_digest",
                "authority_scope_schema_id",
                "authority_scope_digest",
            },
        )
        self.assertEqual(recall_entry["role"], AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE)
        self.assertEqual(recall_entry["binding"], recall.payload)
        self.assertEqual(recall_entry["binding_digest"], recall.digest)
        self.assertEqual(
            recall_entry["authority_scope_schema_id"],
            MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
        )
        self.assertEqual(
            recall_entry["authority_scope_digest"],
            MemoryRecallAuthorityScope.from_binding(recall).digest,
        )
        self.assertEqual(observe_entry["role"], AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE)
        self.assertEqual(observe_entry["binding"], observe.payload)
        self.assertEqual(observe_entry["binding_digest"], observe.digest)
        self.assertEqual(
            observe_entry["authority_scope_schema_id"],
            MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
        )
        self.assertEqual(
            observe_entry["authority_scope_digest"],
            MemoryObserveAuthorityScope.from_binding(observe).digest,
        )

    def test_same_plugin_may_own_recall_and_observe_roles(self) -> None:
        provider_plugin_id = "ai.example.memory.shared"
        provider_manifest_digest = _digest("shared-memory-manifest")
        provider_runtime_artifact_revision = _digest("shared-memory-artifact")
        binding = _binding(
            recall_bindings=(
                _recall_binding(
                    ordinal=0,
                    provider_id="ai.example.memory.shared_recall",
                    provider_plugin_id=provider_plugin_id,
                    provider_activated_manifest_digest=provider_manifest_digest,
                    provider_runtime_artifact_revision=(provider_runtime_artifact_revision),
                ),
            ),
            observe_bindings=(
                _observe_binding(
                    ordinal=0,
                    provider_id="ai.example.memory.shared_observe",
                    provider_plugin_id=provider_plugin_id,
                    provider_activated_manifest_digest=provider_manifest_digest,
                    provider_runtime_artifact_revision=(provider_runtime_artifact_revision),
                ),
            ),
        )

        self.assertEqual(
            binding.payload["memory_recall_providers"][0]["binding"]["provider"][
                "provider_plugin_id"
            ],
            provider_plugin_id,
        )
        self.assertEqual(
            binding.payload["memory_observe_providers"][0]["binding"]["provider"][
                "provider_plugin_id"
            ],
            provider_plugin_id,
        )

    def test_binding_is_deeply_immutable_and_owns_its_snapshot(self) -> None:
        original = _payload(_binding(recall_count=1, observe_count=1))
        binding = AgentRunMemoryAwareBinding.from_payload(original)
        original["agent_provider"]["provider_id"] = "ai.example.agent.changed"
        original["memory_recall_providers"][0]["binding"]["participant"]["required"] = False

        self.assertEqual(
            binding.payload["agent_provider"]["provider_id"],
            _AGENT_PROVIDER_ID,
        )
        self.assertTrue(
            binding.payload["memory_recall_providers"][0]["binding"]["participant"]["required"]
        )
        with self.assertRaises(FrozenInstanceError):
            binding.payload = {}  # type: ignore[misc]
        with self.assertRaises(TypeError):
            binding.payload["agent_provider"]["provider_id"] = "changed"  # type: ignore[index]
        with self.assertRaises(TypeError):
            binding.payload["memory_recall_providers"][0]["role"] = "changed"  # type: ignore[index]

    def test_content_free_binding_exposes_no_semantic_or_runtime_handles(self) -> None:
        payload = _payload(_binding(recall_count=2, observe_count=2))
        keys = _all_keys(payload)
        forbidden = {
            "prompt",
            "content",
            "content_hash",
            "text",
            "vector",
            "score",
            "handle",
            "path",
            "sql",
            "callable",
            "secret",
            "invocation_id",
            "causal_id",
            "idempotency_key",
        }

        self.assertFalse(forbidden & keys)
        self.assertNotIn("must-never-persist", repr(_binding(recall_count=1)).lower())


class MemoryAwareAgentRunGoldenDigestTests(unittest.TestCase):
    def test_zero_one_and_many_golden_digests_are_exact(self) -> None:
        cases = (
            (_binding(), _ZERO_BINDING_DIGEST, _ZERO_AUTHORITY_DIGEST),
            (
                _binding(recall_count=1, observe_count=1),
                _ONE_BINDING_DIGEST,
                _ONE_AUTHORITY_DIGEST,
            ),
            (
                _binding(recall_count=3, observe_count=2),
                _MANY_BINDING_DIGEST,
                _MANY_AUTHORITY_DIGEST,
            ),
        )

        for binding, binding_digest, authority_digest in cases:
            with self.subTest(participants=_participant_counts(binding)):
                authority = _authority(binding)
                self.assertEqual(independent_digest(binding.payload), binding_digest)
                self.assertEqual(binding.digest, binding_digest)
                self.assertEqual(
                    agent_run_memory_aware_binding_digest(binding),
                    binding_digest,
                )
                self.assertEqual(independent_digest(authority.payload), authority_digest)
                self.assertEqual(authority.digest, authority_digest)
                self.assertEqual(
                    agent_run_memory_aware_authority_scope_digest(authority),
                    authority_digest,
                )

    def test_participant_order_is_digest_significant(self) -> None:
        first = _recall_binding(
            ordinal=0,
            provider_id="ai.example.memory.recall_first",
        )
        second = _recall_binding(
            ordinal=1,
            provider_id="ai.example.memory.recall_second",
        )
        reversed_first = _recall_binding(
            ordinal=0,
            provider_id="ai.example.memory.recall_second",
        )
        reversed_second = _recall_binding(
            ordinal=1,
            provider_id="ai.example.memory.recall_first",
        )

        forward = _binding(recall_bindings=(first, second))
        reverse = _binding(recall_bindings=(reversed_first, reversed_second))

        self.assertNotEqual(forward.digest, reverse.digest)
        self.assertNotEqual(_authority(forward).digest, _authority(reverse).digest)


class MemoryAwareAgentRunBindingValidationTests(unittest.TestCase):
    def test_closed_top_provider_and_memory_entry_shapes_reject_drift(self) -> None:
        valid = _payload(_binding(recall_count=1))
        candidates = (
            valid | {"unknown": True},
            {key: value for key, value in valid.items() if key != "runtime_requirement_digest"},
            valid
            | {
                "agent_provider": dict(valid["agent_provider"])
                | {"agent_run_contract_digest": _digest("forbidden-sidecar")}
            },
            valid | {"model_provider": dict(valid["model_provider"]) | {"contract_sidecar": {}}},
            _mutate_memory_entry(valid, "memory_recall_providers", 0, unknown=True),
        )

        for candidate in candidates:
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareBinding.from_payload(candidate)

    def test_exact_scalar_types_and_bounded_identities_are_enforced(self) -> None:
        valid = _payload(_binding())
        cyclic: list[Any] = []
        cyclic.append(cyclic)
        candidates = (
            _DictSubclass(valid),
            valid | {"schema_version": True},
            valid | {"selected_model_id": _StringSubclass(_MODEL_ID)},
            valid | {"selected_model_id": "m" * 256},
            valid | {"memory_recall_providers": ()},
            valid | {"memory_recall_providers": _ListSubclass()},
            valid | {"memory_recall_providers": cyclic},
            valid | {"agent_provider": _DictSubclass(valid["agent_provider"])},
            valid
            | {"agent_provider": dict(valid["agent_provider"]) | {"provider_id": "Agent.Provider"}},
            valid
            | {
                "agent_provider": dict(valid["agent_provider"])
                | {"provider_id": "a." + ("b" * 254)}
            },
            valid
            | {
                "model_provider": dict(valid["model_provider"])
                | {"provider_plugin_id": _StringSubclass(_MODEL_PLUGIN_ID)}
            },
        )

        for candidate in candidates:
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareBinding.from_payload(candidate)

    def test_from_parts_requires_exact_typed_tuples_and_rejects_65(self) -> None:
        recall = _recall_binding(ordinal=0)
        maximum = _binding(recall_count=64, observe_count=64)

        self.assertEqual(len(maximum.payload["memory_recall_providers"]), 64)
        self.assertEqual(len(maximum.payload["memory_observe_providers"]), 64)
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _binding(recall_bindings=[recall])  # type: ignore[arg-type]
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _binding(recall_bindings=(_observe_binding(ordinal=0),))  # type: ignore[arg-type]
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _binding(recall_bindings=(recall,) * 65)

    def test_sparse_reordered_and_duplicate_ordinals_are_rejected(self) -> None:
        two = _payload(_binding(recall_count=2))
        sparse = _payload(_binding(recall_count=1))
        sparse_binding = dict(sparse["memory_recall_providers"][0]["binding"])
        sparse_binding["participant"] = {"ordinal": 1, "required": True}
        _install_memory_binding(sparse, "memory_recall_providers", 0, sparse_binding)

        reordered = _payload(_binding(recall_count=2))
        reordered["memory_recall_providers"].reverse()

        duplicate = _payload(_binding(recall_count=2))
        duplicate_binding = dict(duplicate["memory_recall_providers"][1]["binding"])
        duplicate_binding["participant"] = {"ordinal": 0, "required": False}
        _install_memory_binding(duplicate, "memory_recall_providers", 1, duplicate_binding)

        for candidate in (sparse, reordered, duplicate, two | {"schema_version": 1.0}):
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareBinding.from_payload(candidate)

    def test_duplicate_provider_ids_are_rejected_within_each_role(self) -> None:
        for bindings in (
            (
                _recall_binding(ordinal=0, provider_id="ai.example.memory.duplicate"),
                _recall_binding(ordinal=1, provider_id="ai.example.memory.duplicate"),
            ),
            (
                _observe_binding(ordinal=0, provider_id="ai.example.memory.duplicate"),
                _observe_binding(ordinal=1, provider_id="ai.example.memory.duplicate"),
            ),
        ):
            with self.subTest(binding_type=type(bindings[0]).__name__):
                if type(bindings[0]) is MemoryRecallBinding:
                    with self.assertRaises(AgentRunMemoryAwareContractValidationError):
                        _binding(recall_bindings=bindings)  # type: ignore[arg-type]
                else:
                    with self.assertRaises(AgentRunMemoryAwareContractValidationError):
                        _binding(observe_bindings=bindings)  # type: ignore[arg-type]

    def test_provider_ids_are_globally_unique_and_distinct_from_owner_plugins(self) -> None:
        duplicate_across_memory_roles = (
            _recall_binding(
                ordinal=0,
                provider_id="ai.example.memory.cross_role",
            ),
            _observe_binding(
                ordinal=0,
                provider_id="ai.example.memory.cross_role",
            ),
        )
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _binding(
                recall_bindings=(duplicate_across_memory_roles[0],),
                observe_bindings=(duplicate_across_memory_roles[1],),
            )

        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _binding(
                recall_bindings=(_recall_binding(ordinal=0, provider_id=_AGENT_PROVIDER_ID),),
            )
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _binding(
                observe_bindings=(_observe_binding(ordinal=0, provider_id=_MODEL_PROVIDER_ID),),
            )

        invalid_outer = _payload(_binding())
        invalid_outer["agent_provider"]["provider_id"] = _AGENT_PLUGIN_ID
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            AgentRunMemoryAwareBinding.from_payload(invalid_outer)

    def test_one_plugin_cannot_claim_conflicting_active_artifacts_across_roles(self) -> None:
        provider_plugin_id = "ai.example.memory.shared"
        recall = _recall_binding(
            ordinal=0,
            provider_id="ai.example.memory.shared_recall",
            provider_plugin_id=provider_plugin_id,
            provider_activated_manifest_digest=_digest("shared-manifest"),
            provider_runtime_artifact_revision=_digest("shared-artifact"),
        )
        conflicts = (
            _observe_binding(
                ordinal=0,
                provider_id="ai.example.memory.shared_observe",
                provider_plugin_id=provider_plugin_id,
                provider_activated_manifest_digest=_digest("other-manifest"),
                provider_runtime_artifact_revision=_digest("shared-artifact"),
            ),
            _observe_binding(
                ordinal=0,
                provider_id="ai.example.memory.shared_observe",
                provider_plugin_id=provider_plugin_id,
                provider_activated_manifest_digest=_digest("shared-manifest"),
                provider_runtime_artifact_revision=_digest("other-artifact"),
            ),
        )
        for observe in conflicts:
            with (
                self.subTest(observe=observe),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                _binding(
                    recall_bindings=(recall,),
                    observe_bindings=(observe,),
                )

        self_owned = _recall_binding(
            ordinal=0,
            provider_id="ai.example.agent.memory_recall",
            provider_plugin_id=_AGENT_PLUGIN_ID,
            provider_activated_manifest_digest=_AGENT_MANIFEST_DIGEST,
            provider_runtime_artifact_revision=_AGENT_ARTIFACT_REVISION,
        )
        self.assertIsInstance(
            _binding(recall_bindings=(self_owned,)),
            AgentRunMemoryAwareBinding,
        )
        conflicting_self_owned = _recall_binding(
            ordinal=0,
            provider_id="ai.example.agent.memory_recall",
            provider_plugin_id=_AGENT_PLUGIN_ID,
            provider_activated_manifest_digest=_AGENT_MANIFEST_DIGEST,
            provider_runtime_artifact_revision=_digest("other-agent-artifact"),
        )
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _binding(recall_bindings=(conflicting_self_owned,))

    def test_schema_role_capability_and_caller_mismatches_are_rejected(self) -> None:
        valid = _payload(_binding(recall_count=1))
        wrong_schema = valid | {"schema_id": "agent.run.binding.v1"}
        wrong_role = _mutate_memory_entry(
            valid,
            "memory_recall_providers",
            0,
            role=AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
        )
        wrong_scope_schema = _mutate_memory_entry(
            valid,
            "memory_recall_providers",
            0,
            authority_scope_schema_id=MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
        )
        wrong_capability = _payload(_binding(recall_count=1))
        nested = dict(wrong_capability["memory_recall_providers"][0]["binding"])
        nested["provider"] = dict(nested["provider"]) | {"capability_name": "memory.observe"}
        wrong_capability["memory_recall_providers"][0]["binding"] = nested

        for candidate in (wrong_schema, wrong_role, wrong_scope_schema, wrong_capability):
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareBinding.from_payload(candidate)

        for wrong_caller in (
            _recall_binding(ordinal=0, caller_plugin_id="ai.example.agent.other"),
            _recall_binding(
                ordinal=0,
                caller_activated_manifest_digest=_digest("other-agent-manifest"),
            ),
        ):
            with self.assertRaises(AgentRunMemoryAwareContractValidationError):
                _binding(recall_bindings=(wrong_caller,))

    def test_every_runtime_artifact_is_required_and_canonical(self) -> None:
        valid = _payload(_binding(recall_count=1))
        missing_agent = valid | {
            "agent_provider": dict(valid["agent_provider"]) | {"runtime_artifact_revision": None}
        }
        invalid_model = valid | {
            "model_provider": dict(valid["model_provider"])
            | {"runtime_artifact_revision": "sha256:" + ("A" * 64)}
        }
        invalid_memory = _payload(_binding(recall_count=1))
        nested = dict(invalid_memory["memory_recall_providers"][0]["binding"])
        nested["provider"] = dict(nested["provider"]) | {"runtime_artifact_revision": None}
        invalid_memory["memory_recall_providers"][0]["binding"] = nested

        for candidate in (missing_agent, invalid_model, invalid_memory):
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareBinding.from_payload(candidate)

    def test_all_stored_digests_are_canonical_and_recomputed_where_derivable(self) -> None:
        valid = _payload(_binding(recall_count=1))
        invalid = (
            valid | {"runtime_requirement_digest": "sha256:" + ("A" * 64)},
            valid | {"model_authority_scope_digest": _digest("wrong-model-scope")},
            _mutate_memory_entry(
                valid,
                "memory_recall_providers",
                0,
                binding_digest=_digest("wrong-memory-binding"),
            ),
            _mutate_memory_entry(
                valid,
                "memory_recall_providers",
                0,
                authority_scope_digest=_digest("wrong-memory-scope"),
            ),
        )

        for candidate in invalid:
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareBinding.from_payload(candidate)

    def test_final_model_must_be_terminal_and_owned_by_a_different_plugin(self) -> None:
        composite_scope = _model_scope(
            provider_class=PROVIDER_CLASS_COMPOSITE_MODEL,
            data_egress_class=DATA_EGRESS_CLASS_DELEGATED,
        )
        same_plugin_scope = _model_scope(
            provider_id="ai.example.agent.model",
            provider_plugin_id=_AGENT_PLUGIN_ID,
        )

        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _binding(model_authority_scope=composite_scope)
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _binding(model_authority_scope=same_plugin_scope)

    def test_model_scope_digest_must_cover_exact_terminal_metadata(self) -> None:
        valid = _payload(_binding())
        valid["selected_model_id"] = "fixture:other-model"

        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            AgentRunMemoryAwareBinding.from_payload(valid)


class MemoryAwareAgentRunAuthorityScopeTests(unittest.TestCase):
    def test_from_parts_derives_exact_closed_scope_from_binding(self) -> None:
        binding = _binding(recall_count=2, observe_count=1)
        scope = _authority(binding)

        self.assertEqual(
            set(scope.payload),
            AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_FIELDS,
        )
        self.assertEqual(scope.schema_id, AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID)
        self.assertEqual(
            scope.payload["agent_provider"],
            {
                "provider_id": _AGENT_PROVIDER_ID,
                "provider_plugin_id": _AGENT_PLUGIN_ID,
                "provider_class": AGENT_RUN_AGENT_PROVIDER_CLASS,
                "direct_egress_class": AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
            },
        )
        self.assertEqual(scope.payload["binding_digest"], binding.digest)
        self.assertEqual(
            scope.payload["model_authority_scope"],
            _model_scope_for_binding(binding).payload,
        )
        for position, entry in enumerate(scope.payload["memory_recall_authority_scopes"]):
            memory_binding = MemoryRecallBinding.from_payload(
                binding.payload["memory_recall_providers"][position]["binding"]
            )
            self.assertEqual(
                entry,
                {
                    "role": AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
                    "participant_ordinal": position,
                    "participant_required": memory_binding.payload["participant"]["required"],
                    "authority_scope_schema_id": MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
                    "authority_scope": MemoryRecallAuthorityScope.from_binding(
                        memory_binding
                    ).payload,
                },
            )
        validate_agent_run_memory_aware_authority_scope_matches_binding(scope, binding)
        self.assertEqual(AgentRunMemoryAwareAuthorityScope.from_payload(scope.payload), scope)

    def test_from_parts_accepts_no_arbitrary_memory_authority_inputs(self) -> None:
        parameters = inspect.signature(AgentRunMemoryAwareAuthorityScope.from_parts).parameters

        self.assertEqual(
            set(parameters),
            {
                "agent_provider_id",
                "agent_provider_plugin_id",
                "model_authority_scope",
                "binding",
            },
        )
        self.assertFalse(any("memory" in name for name in parameters))

    def test_authority_scope_is_deeply_immutable_and_owns_its_snapshot(self) -> None:
        original = _payload(_authority(_binding(recall_count=1, observe_count=1)))
        scope = AgentRunMemoryAwareAuthorityScope.from_payload(original)
        original["agent_provider"]["provider_id"] = "ai.example.agent.changed"
        original["memory_recall_authority_scopes"][0]["participant_required"] = False

        self.assertEqual(scope.payload["agent_provider"]["provider_id"], _AGENT_PROVIDER_ID)
        self.assertTrue(scope.payload["memory_recall_authority_scopes"][0]["participant_required"])
        with self.assertRaises(FrozenInstanceError):
            scope.payload = {}  # type: ignore[misc]
        with self.assertRaises(TypeError):
            scope.payload["model_authority_scope"]["model"]["model_id"] = "other"  # type: ignore[index]

    def test_closed_fields_exact_types_and_dense_authority_order_are_enforced(self) -> None:
        valid = _payload(_authority(_binding(recall_count=2)))
        extra = valid | {"authority_token": "forbidden"}
        nested_extra = _payload(_authority(_binding(recall_count=1)))
        nested_extra["memory_recall_authority_scopes"][0]["unknown"] = True
        wrong_bool = _payload(_authority(_binding(recall_count=1)))
        wrong_bool["memory_recall_authority_scopes"][0]["participant_required"] = 1
        wrong_ordinal = _payload(_authority(_binding(recall_count=1)))
        wrong_ordinal["memory_recall_authority_scopes"][0]["participant_ordinal"] = 1
        reordered = _payload(_authority(_binding(recall_count=2)))
        reordered["memory_recall_authority_scopes"].reverse()
        sixty_five = _payload(_authority(_binding(recall_count=1)))
        sixty_five["memory_recall_authority_scopes"] *= 65
        duplicate_provider = _payload(_authority(_binding(recall_count=2)))
        first_provider_id = duplicate_provider["memory_recall_authority_scopes"][0][
            "authority_scope"
        ]["provider"]["provider_id"]
        duplicate_provider["memory_recall_authority_scopes"][1]["authority_scope"]["provider"][
            "provider_id"
        ] = first_provider_id
        wrong_schema = _payload(_authority(_binding(recall_count=1)))
        wrong_schema["memory_recall_authority_scopes"][0]["authority_scope_schema_id"] = (
            MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID
        )

        for candidate in (
            extra,
            nested_extra,
            wrong_bool,
            wrong_ordinal,
            reordered,
            sixty_five,
            duplicate_provider,
            wrong_schema,
            valid | {"schema_version": _IntSubclass(1)},
        ):
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareAuthorityScope.from_payload(candidate)

    def test_authority_scope_rejects_global_provider_identity_collisions(self) -> None:
        binding = _binding(recall_count=1, observe_count=1)
        duplicate = _payload(_authority(binding))
        recall_provider_id = duplicate["memory_recall_authority_scopes"][0]["authority_scope"][
            "provider"
        ]["provider_id"]
        duplicate["memory_observe_authority_scopes"][0]["authority_scope"]["provider"][
            "provider_id"
        ] = recall_provider_id
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            AgentRunMemoryAwareAuthorityScope.from_payload(duplicate)

        self_owned_identity = _payload(_authority(_binding()))
        self_owned_identity["agent_provider"]["provider_id"] = _AGENT_PLUGIN_ID
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            AgentRunMemoryAwareAuthorityScope.from_payload(self_owned_identity)

    def test_standalone_authority_scope_bounds_model_identities(self) -> None:
        valid = _payload(_authority(_binding()))
        long_provider = _payload_dict(valid)
        long_provider["model_authority_scope"]["provider"]["provider_id"] = "a." + ("b" * 254)
        long_model = _payload_dict(valid)
        long_model["model_authority_scope"]["model"]["model_id"] = "m" * 256
        long_connection = _payload_dict(valid)
        long_connection["model_authority_scope"]["connection"]["connection_type_id"] = "c" * 256

        for candidate in (long_provider, long_model, long_connection):
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareAuthorityScope.from_payload(candidate)

    def test_exact_cross_match_rejects_every_independent_scope_mutation(self) -> None:
        binding = _binding(recall_count=1, observe_count=1)
        valid = _payload(_authority(binding))

        agent = _payload_dict(valid)
        agent["agent_provider"] = dict(agent["agent_provider"]) | {
            "provider_id": "ai.example.agent.other"
        }

        model = _payload_dict(valid)
        model["model_authority_scope"] = _model_scope(model_id="fixture:other").payload

        required = _payload_dict(valid)
        required["memory_recall_authority_scopes"][0]["participant_required"] = False

        memory_scope = _payload_dict(valid)
        alternate_binding = _recall_binding(
            ordinal=0,
            provider_id="ai.example.memory.alternate",
        )
        memory_scope["memory_recall_authority_scopes"][0]["authority_scope"] = _payload(
            MemoryRecallAuthorityScope.from_binding(alternate_binding)
        )

        digest = _payload_dict(valid)
        digest["binding_digest"] = _digest("other-binding")

        for candidate in (agent, model, required, memory_scope, digest):
            with self.subTest(candidate=candidate):
                candidate_scope = AgentRunMemoryAwareAuthorityScope.from_payload(candidate)
                with self.assertRaises(AgentRunMemoryAwareContractValidationError):
                    validate_agent_run_memory_aware_authority_scope_matches_binding(
                        candidate_scope,
                        binding,
                    )

    def test_from_parts_rejects_wrong_agent_model_or_binding(self) -> None:
        binding = _binding()
        model_scope = _model_scope_for_binding(binding)
        other_model_scope = _model_scope(model_id="fixture:other")

        for overrides in (
            {"agent_provider_id": "ai.example.agent.other"},
            {"agent_provider_plugin_id": "ai.example.agent.other"},
            {"model_authority_scope": other_model_scope},
        ):
            kwargs: dict[str, Any] = {
                "agent_provider_id": _AGENT_PROVIDER_ID,
                "agent_provider_plugin_id": _AGENT_PLUGIN_ID,
                "model_authority_scope": model_scope,
                "binding": binding,
            }
            kwargs.update(overrides)
            with (
                self.subTest(overrides=overrides),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareAuthorityScope.from_parts(**kwargs)

        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            AgentRunMemoryAwareAuthorityScope.from_parts(
                agent_provider_id=_AGENT_PROVIDER_ID,
                agent_provider_plugin_id=_AGENT_PLUGIN_ID,
                model_authority_scope=model_scope,
                binding=object(),  # type: ignore[arg-type]
            )

    def test_digest_and_validation_helpers_require_exact_contract_types(self) -> None:
        binding = _binding()
        scope = _authority(binding)

        invalid_calls = (
            (agent_run_memory_aware_binding_digest, scope),
            (agent_run_memory_aware_authority_scope_digest, binding),
        )
        for function, value in invalid_calls:
            with (
                self.subTest(function=function.__name__),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                function(value)  # type: ignore[arg-type]
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            validate_agent_run_memory_aware_authority_scope_matches_binding(
                object(),  # type: ignore[arg-type]
                binding,
            )
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            validate_agent_run_memory_aware_authority_scope_matches_binding(
                scope,
                object(),  # type: ignore[arg-type]
            )

    def test_public_payload_validators_return_deep_frozen_contracts(self) -> None:
        binding = _binding(recall_count=1)
        scope = _authority(binding)

        validated_binding = validate_agent_run_memory_aware_binding_payload(_payload(binding))
        validated_scope = validate_agent_run_memory_aware_authority_scope_payload(_payload(scope))

        with self.assertRaises(TypeError):
            validated_binding["memory_recall_providers"][0]["binding"]["caller"]["plugin_id"] = (
                "other"  # type: ignore[index]
            )
        with self.assertRaises(TypeError):
            validated_scope["memory_recall_authority_scopes"][0]["authority_scope"]["provider"][
                "provider_id"
            ] = "other"  # type: ignore[index]


def _binding(
    *,
    recall_count: int = 0,
    observe_count: int = 0,
    recall_bindings: tuple[MemoryRecallBinding, ...] | None = None,
    observe_bindings: tuple[MemoryObserveBinding, ...] | None = None,
    model_authority_scope: ModelInferenceAuthorityScope | None = None,
) -> AgentRunMemoryAwareBinding:
    recalls = (
        tuple(_recall_binding(ordinal=index) for index in range(recall_count))
        if recall_bindings is None
        else recall_bindings
    )
    observes = (
        tuple(_observe_binding(ordinal=index) for index in range(observe_count))
        if observe_bindings is None
        else observe_bindings
    )
    model_scope = model_authority_scope or _model_scope()
    provider = model_scope.payload["provider"]
    return AgentRunMemoryAwareBinding.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        agent_activated_manifest_digest=_AGENT_MANIFEST_DIGEST,
        agent_runtime_artifact_revision=_AGENT_ARTIFACT_REVISION,
        model_provider_id=provider["provider_id"],
        model_provider_plugin_id=provider["provider_plugin_id"],
        model_activated_manifest_digest=_MODEL_MANIFEST_DIGEST,
        model_runtime_artifact_revision=_MODEL_ARTIFACT_REVISION,
        model_provider_class=provider["provider_class"],
        model_data_egress_class=model_scope.payload["data_egress"]["class"],
        model_connection_type_id=model_scope.payload["connection"]["connection_type_id"],
        selected_model_id=model_scope.payload["model"]["model_id"],
        model_authority_scope_digest=model_scope.digest,
        memory_recall_bindings=recalls,
        memory_observe_bindings=observes,
        runtime_requirement_digest=_RUNTIME_REQUIREMENT_DIGEST,
    )


def _authority(binding: AgentRunMemoryAwareBinding) -> AgentRunMemoryAwareAuthorityScope:
    return AgentRunMemoryAwareAuthorityScope.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        model_authority_scope=_model_scope_for_binding(binding),
        binding=binding,
    )


def _model_scope(
    *,
    provider_id: str = _MODEL_PROVIDER_ID,
    provider_plugin_id: str = _MODEL_PLUGIN_ID,
    provider_class: str = PROVIDER_CLASS_DETERMINISTIC_TEST,
    model_id: str = _MODEL_ID,
    data_egress_class: str = DATA_EGRESS_CLASS_NONE,
    connection_type_id: str | None = None,
) -> ModelInferenceAuthorityScope:
    return ModelInferenceAuthorityScope.from_parts(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_class=provider_class,
        model_id=model_id,
        data_egress_class=data_egress_class,
        connection_type_id=connection_type_id,
    )


def _model_scope_for_binding(
    binding: AgentRunMemoryAwareBinding,
) -> ModelInferenceAuthorityScope:
    provider = binding.payload["model_provider"]
    return ModelInferenceAuthorityScope.from_parts(
        provider_id=provider["provider_id"],
        provider_plugin_id=provider["provider_plugin_id"],
        provider_class=provider["provider_class"],
        model_id=binding.payload["selected_model_id"],
        data_egress_class=provider["data_egress_class"],
        connection_type_id=provider["connection_type_id"],
    )


def _recall_binding(
    *,
    ordinal: int,
    required: bool | None = None,
    caller_plugin_id: str = _AGENT_PLUGIN_ID,
    caller_activated_manifest_digest: str = _AGENT_MANIFEST_DIGEST,
    provider_id: str | None = None,
    provider_plugin_id: str | None = None,
    provider_activated_manifest_digest: str | None = None,
    provider_runtime_artifact_revision: str | None = None,
) -> MemoryRecallBinding:
    return MemoryRecallBinding.from_parts(
        **_memory_binding_parts(
            operation="recall",
            ordinal=ordinal,
            required=required,
            caller_plugin_id=caller_plugin_id,
            caller_activated_manifest_digest=caller_activated_manifest_digest,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
            provider_activated_manifest_digest=provider_activated_manifest_digest,
            provider_runtime_artifact_revision=provider_runtime_artifact_revision,
        )
    )


def _observe_binding(
    *,
    ordinal: int,
    required: bool | None = None,
    caller_plugin_id: str = _AGENT_PLUGIN_ID,
    caller_activated_manifest_digest: str = _AGENT_MANIFEST_DIGEST,
    provider_id: str | None = None,
    provider_plugin_id: str | None = None,
    provider_activated_manifest_digest: str | None = None,
    provider_runtime_artifact_revision: str | None = None,
) -> MemoryObserveBinding:
    return MemoryObserveBinding.from_parts(
        **_memory_binding_parts(
            operation="observe",
            ordinal=ordinal,
            required=required,
            caller_plugin_id=caller_plugin_id,
            caller_activated_manifest_digest=caller_activated_manifest_digest,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
            provider_activated_manifest_digest=provider_activated_manifest_digest,
            provider_runtime_artifact_revision=provider_runtime_artifact_revision,
        )
    )


def _memory_binding_parts(
    *,
    operation: str,
    ordinal: int,
    required: bool | None,
    caller_plugin_id: str,
    caller_activated_manifest_digest: str,
    provider_id: str | None,
    provider_plugin_id: str | None,
    provider_activated_manifest_digest: str | None,
    provider_runtime_artifact_revision: str | None,
) -> dict[str, Any]:
    label = f"{operation}-{ordinal}"
    resolved_provider_plugin_id = provider_plugin_id or f"ai.example.memory.plugin_{ordinal}"
    return {
        "caller_plugin_id": caller_plugin_id,
        "caller_activated_manifest_digest": caller_activated_manifest_digest,
        "provider_id": provider_id or f"ai.example.memory.{operation}_{ordinal}",
        "provider_plugin_id": resolved_provider_plugin_id,
        "provider_activated_manifest_digest": (
            provider_activated_manifest_digest or _digest(f"{resolved_provider_plugin_id}-manifest")
        ),
        "provider_runtime_artifact_revision": (
            provider_runtime_artifact_revision or _digest(f"{resolved_provider_plugin_id}-artifact")
        ),
        "participant_ordinal": ordinal,
        "participant_required": ordinal % 2 == 0 if required is None else required,
        "memory_scope_digest": _digest(f"{label}-scope"),
        "recipient_digest": _digest(f"{label}-recipient"),
        "downstream_flow_digest": _digest(f"{label}-flow"),
        "policy_digest": _digest(f"{label}-policy"),
        "limits_digest": _digest(f"{label}-limits"),
        "dependency_digest": _digest(f"{label}-dependency"),
    }


def _install_memory_binding(
    outer_payload: dict[str, Any],
    field_name: str,
    index: int,
    nested_payload: dict[str, Any],
) -> None:
    if field_name == "memory_recall_providers":
        binding = MemoryRecallBinding.from_payload(nested_payload)
        authority_scope = MemoryRecallAuthorityScope.from_binding(binding)
    else:
        binding = MemoryObserveBinding.from_payload(nested_payload)
        authority_scope = MemoryObserveAuthorityScope.from_binding(binding)
    entry = outer_payload[field_name][index]
    entry["binding"] = _payload(binding)
    entry["binding_digest"] = binding.digest
    entry["authority_scope_schema_id"] = authority_scope.schema_id
    entry["authority_scope_digest"] = authority_scope.digest


def _mutate_memory_entry(
    payload: dict[str, Any],
    field_name: str,
    index: int,
    **changes: Any,
) -> dict[str, Any]:
    changed = _payload_dict(payload)
    changed[field_name][index].update(changes)
    return changed


def _payload(value: Any) -> dict[str, Any]:
    compatible = to_json_compatible(value.payload)
    if not isinstance(compatible, dict):
        raise AssertionError("test payload must be an object")
    return compatible


def _payload_dict(value: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(value, allow_nan=False))


def _participant_counts(binding: AgentRunMemoryAwareBinding) -> tuple[int, int]:
    return (
        len(binding.payload["memory_recall_providers"]),
        len(binding.payload["memory_observe_providers"]),
    )


def _all_keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | set().union(*(_all_keys(item) for item in value.values()), set())
    if isinstance(value, list):
        return set().union(*(_all_keys(item) for item in value), set())
    return set()


def _digest(label: str) -> str:
    return f"sha256:{hashlib.sha256(label.encode('utf-8')).hexdigest()}"


def independent_digest(payload: Any) -> str:
    encoded = json.dumps(
        to_json_compatible(payload),
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


if __name__ == "__main__":
    unittest.main()
