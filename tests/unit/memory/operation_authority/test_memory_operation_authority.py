from __future__ import annotations

import unittest

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_OBSERVE_BINDING_SCHEMA_ID,
    MEMORY_OPERATION_MAX_PARTICIPANTS,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_BINDING_SCHEMA_ID,
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryOperationAuthorityValidationError,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
    memory_observe_authority_scope_digest,
    memory_observe_binding_digest,
    memory_recall_authority_scope_digest,
    memory_recall_binding_digest,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

_CALLER_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_PROVIDER_MANIFEST_DIGEST = "sha256:" + ("2" * 64)
_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("3" * 64)
_MEMORY_SCOPE_DIGEST = "sha256:" + ("4" * 64)
_RECIPIENT_DIGEST = "sha256:" + ("5" * 64)
_DOWNSTREAM_FLOW_DIGEST = "sha256:" + ("6" * 64)
_POLICY_DIGEST = "sha256:" + ("7" * 64)
_LIMITS_DIGEST = "sha256:" + ("8" * 64)
_DEPENDENCY_DIGEST = "sha256:" + ("9" * 64)


class _StringSubclass(str):
    pass


class _IntSubclass(int):
    pass


def _binding_parts(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "caller_plugin_id": "ai.branespace.agent.fixture",
        "caller_activated_manifest_digest": _CALLER_MANIFEST_DIGEST,
        "provider_id": "fixture.memory.provider",
        "provider_plugin_id": "ai.branespace.memory.fixture",
        "provider_activated_manifest_digest": _PROVIDER_MANIFEST_DIGEST,
        "provider_runtime_artifact_revision": _RUNTIME_ARTIFACT_REVISION,
        "participant_ordinal": 0,
        "participant_required": True,
        "memory_scope_digest": _MEMORY_SCOPE_DIGEST,
        "recipient_digest": _RECIPIENT_DIGEST,
        "downstream_flow_digest": _DOWNSTREAM_FLOW_DIGEST,
        "policy_digest": _POLICY_DIGEST,
        "limits_digest": _LIMITS_DIGEST,
        "dependency_digest": _DEPENDENCY_DIGEST,
    }
    values.update(overrides)
    return values


def _observe_binding(**overrides: object) -> MemoryObserveBinding:
    return MemoryObserveBinding.from_parts(**_binding_parts(**overrides))


def _recall_binding(**overrides: object) -> MemoryRecallBinding:
    return MemoryRecallBinding.from_parts(**_binding_parts(**overrides))


def _mutable_payload(value: object) -> dict[str, object]:
    payload = to_json_compatible(value.payload)  # type: ignore[attr-defined]
    if not isinstance(payload, dict):
        raise AssertionError("test authority payload must be an object")
    return payload


class MemoryOperationBindingTests(unittest.TestCase):
    def test_accepted_binding_identities_are_literal_and_operation_specific(self) -> None:
        self.assertEqual(MEMORY_OBSERVE_BINDING_SCHEMA_ID, "memory.observe.binding.v1")
        self.assertEqual(MEMORY_RECALL_BINDING_SCHEMA_ID, "memory.recall.binding.v1")
        self.assertIsNot(MemoryObserveBinding, MemoryRecallBinding)

        observe = _observe_binding()
        recall = _recall_binding()
        self.assertEqual(observe.schema_id, MEMORY_OBSERVE_BINDING_SCHEMA_ID)
        self.assertEqual(observe.capability_name, MEMORY_OBSERVE_CAPABILITY_NAME)
        self.assertEqual(recall.schema_id, MEMORY_RECALL_BINDING_SCHEMA_ID)
        self.assertEqual(recall.capability_name, MEMORY_RECALL_CAPABILITY_NAME)
        self.assertNotEqual(observe.digest, recall.digest)

    def test_binding_seals_the_exact_content_free_plan_shape(self) -> None:
        binding = _observe_binding(participant_ordinal=3, participant_required=False)

        self.assertEqual(
            binding.payload,
            {
                "schema_id": MEMORY_OBSERVE_BINDING_SCHEMA_ID,
                "schema_version": 1,
                "caller": {
                    "plugin_id": "ai.branespace.agent.fixture",
                    "activated_manifest_digest": _CALLER_MANIFEST_DIGEST,
                },
                "provider": {
                    "provider_id": "fixture.memory.provider",
                    "provider_plugin_id": "ai.branespace.memory.fixture",
                    "capability_name": MEMORY_OBSERVE_CAPABILITY_NAME,
                    "risk_class": RiskClass.HIGH.value,
                    "activated_manifest_digest": _PROVIDER_MANIFEST_DIGEST,
                    "runtime_artifact_revision": _RUNTIME_ARTIFACT_REVISION,
                },
                "contract": {
                    "steward_plugin_id": MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
                    "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
                    "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
                },
                "participant": {"ordinal": 3, "required": False},
                "memory_scope_digest": _MEMORY_SCOPE_DIGEST,
                "recipient_digest": _RECIPIENT_DIGEST,
                "downstream_flow_digest": _DOWNSTREAM_FLOW_DIGEST,
                "policy_digest": _POLICY_DIGEST,
                "limits_digest": _LIMITS_DIGEST,
                "dependency_digest": _DEPENDENCY_DIGEST,
                "provider_database_facet_id": MEMORY_PROVIDER_DATABASE_FACET_ID,
            },
        )
        self.assertRegex(binding.digest, r"^sha256:[0-9a-f]{64}$")
        self.assertFalse(hasattr(binding, "__dict__"))
        with self.assertRaises(TypeError):
            binding.payload["schema_version"] = 2  # type: ignore[index]
        with self.assertRaises(TypeError):
            binding.payload["provider"]["provider_id"] = "other.provider"  # type: ignore[index]

    def test_binding_digest_is_canonical_and_covers_every_dynamic_identity(self) -> None:
        original = _observe_binding()
        equivalent = MemoryObserveBinding.from_payload(
            dict(reversed(tuple(_mutable_payload(original).items())))
        )
        self.assertEqual(original.payload, equivalent.payload)
        self.assertEqual(
            memory_observe_binding_digest(original),
            memory_observe_binding_digest(equivalent),
        )

        variants = (
            _observe_binding(caller_plugin_id="ai.branespace.agent.other"),
            _observe_binding(caller_activated_manifest_digest="sha256:" + ("a" * 64)),
            _observe_binding(provider_id="fixture.memory.other"),
            _observe_binding(provider_plugin_id="ai.branespace.memory.other"),
            _observe_binding(provider_activated_manifest_digest="sha256:" + ("b" * 64)),
            _observe_binding(provider_runtime_artifact_revision="sha256:" + ("c" * 64)),
            _observe_binding(participant_ordinal=1),
            _observe_binding(participant_required=False),
            _observe_binding(memory_scope_digest="sha256:" + ("a" * 64)),
            _observe_binding(recipient_digest="sha256:" + ("b" * 64)),
            _observe_binding(downstream_flow_digest="sha256:" + ("c" * 64)),
            _observe_binding(policy_digest="sha256:" + ("d" * 64)),
            _observe_binding(limits_digest="sha256:" + ("e" * 64)),
            _observe_binding(dependency_digest="sha256:" + ("f" * 64)),
        )
        for variant in variants:
            with self.subTest(payload=variant.payload):
                self.assertNotEqual(original.digest, variant.digest)

    def test_binding_rejects_open_or_cross_operation_contract_shapes(self) -> None:
        valid = _mutable_payload(_observe_binding())
        invalid_payloads = (
            valid | {"operation_name": "memory.recall"},
            {key: value for key, value in valid.items() if key != "policy_digest"},
            valid | {"caller": dict(valid["caller"]) | {"unknown": True}},
            valid | {"provider": dict(valid["provider"]) | {"unknown": True}},
            valid | {"contract": dict(valid["contract"]) | {"unknown": True}},
            valid | {"participant": dict(valid["participant"]) | {"unknown": True}},
            valid | {"schema_id": MEMORY_RECALL_BINDING_SCHEMA_ID},
            valid
            | {
                "provider": dict(valid["provider"])
                | {"capability_name": MEMORY_RECALL_CAPABILITY_NAME}
            },
            valid
            | {
                "contract": {
                    "steward_plugin_id": MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
                    "contract_id": MEMORY_RECALL_CONTRACT_ID,
                    "contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
                }
            },
            valid | {"provider_database_facet_id": "generic.database.transaction.v1"},
        )
        for payload in invalid_payloads:
            with (
                self.subTest(payload=payload),
                self.assertRaises(MemoryOperationAuthorityValidationError),
            ):
                MemoryObserveBinding.from_payload(payload)

        with self.assertRaises(MemoryOperationAuthorityValidationError):
            MemoryRecallBinding.from_payload(valid)

    def test_binding_enforces_exact_leaf_types_digests_and_bounded_ordinal(self) -> None:
        invalid_parts = (
            {"caller_plugin_id": _StringSubclass("ai.branespace.agent.fixture")},
            {"caller_plugin_id": "a" * 256},
            {"provider_id": "Fixture.Memory.Provider"},
            {"provider_id": "p" * 256},
            {"provider_id": "p.\ud800"},
            {"provider_plugin_id": "ai.branespace.memory.fixture "},
            {"provider_plugin_id": "p" * 256},
            {"caller_activated_manifest_digest": "sha256:" + ("A" * 64)},
            {"provider_activated_manifest_digest": "2" * 64},
            {"provider_runtime_artifact_revision": None},
            {"participant_ordinal": True},
            {"participant_ordinal": _IntSubclass(0)},
            {"participant_ordinal": -1},
            {"participant_ordinal": MEMORY_OPERATION_MAX_PARTICIPANTS},
            {"participant_required": 1},
            {"memory_scope_digest": "sha256:" + ("A" * 64)},
            {"recipient_digest": _StringSubclass(_RECIPIENT_DIGEST)},
        )
        for overrides in invalid_parts:
            with (
                self.subTest(overrides=overrides),
                self.assertRaises(MemoryOperationAuthorityValidationError),
            ):
                _observe_binding(**overrides)

        payload = _mutable_payload(_observe_binding())
        for invalid_version in (True, 1.0, _IntSubclass(1), 2):
            with (
                self.subTest(invalid_version=invalid_version),
                self.assertRaises(MemoryOperationAuthorityValidationError),
            ):
                MemoryObserveBinding.from_payload(payload | {"schema_version": invalid_version})

    def test_binding_contains_no_database_binding_digest_or_semantic_content(self) -> None:
        binding = _recall_binding()
        representation = repr(to_json_compatible(binding.payload)).lower()
        forbidden_fields = {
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
            "database_binding_digest",
            "database_seal_digest",
            "invocation_id",
            "causal_id",
            "idempotency_key",
            "deadline",
        }

        self.assertFalse(forbidden_fields & set(binding.payload))
        for marker in ("must-never-persist-prompt", "must-never-persist-vector"):
            self.assertNotIn(marker, representation)
        self.assertEqual(
            binding.payload["provider_database_facet_id"],
            MEMORY_PROVIDER_DATABASE_FACET_ID,
        )


class MemoryOperationAuthorityScopeTests(unittest.TestCase):
    def test_accepted_scope_identities_are_literal_and_derived_from_exact_binding(self) -> None:
        self.assertEqual(
            MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
            "memory.observe.authority_scope.v1",
        )
        self.assertEqual(
            MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
            "memory.recall.authority_scope.v1",
        )
        observe_binding = _observe_binding()
        recall_binding = _recall_binding()
        observe = MemoryObserveAuthorityScope.from_binding(observe_binding)
        recall = MemoryRecallAuthorityScope.from_binding(recall_binding)

        self.assertEqual(observe.schema_id, MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID)
        self.assertEqual(recall.schema_id, MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID)
        self.assertEqual(observe.payload["binding_digest"], observe_binding.digest)
        self.assertEqual(recall.payload["binding_digest"], recall_binding.digest)
        self.assertEqual(observe.payload["provider"], observe_binding.payload["provider"])
        self.assertEqual(observe.payload["contract"], observe_binding.payload["contract"])
        self.assertEqual(
            set(observe.payload),
            {
                "schema_version",
                "provider",
                "contract",
                "memory_scope_digest",
                "recipient_digest",
                "downstream_flow_digest",
                "policy_digest",
                "binding_digest",
            },
        )

    def test_scope_digest_is_canonical_immutable_and_compatible_with_grant_storage(self) -> None:
        binding = _recall_binding()
        scope = MemoryRecallAuthorityScope.from_binding(binding)
        equivalent = MemoryRecallAuthorityScope.from_payload(
            dict(reversed(tuple(_mutable_payload(scope).items())))
        )
        self.assertEqual(scope.payload, equivalent.payload)
        self.assertEqual(
            memory_recall_authority_scope_digest(scope),
            memory_recall_authority_scope_digest(equivalent),
        )
        self.assertRegex(scope.digest, r"^sha256:[0-9a-f]{64}$")
        with self.assertRaises(TypeError):
            scope.payload["policy_digest"] = "sha256:" + ("a" * 64)  # type: ignore[index]

        record = ScopedPermissionGrantRecord(
            caller_plugin_id=binding.caller_plugin_id,
            capability_name=binding.capability_name,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            granted_by="local.node.operator",
            granted_at="2026-07-18T00:00:00Z",
        )
        self.assertEqual(record.authority_scope, scope.payload)
        self.assertEqual(record.to_grant().authority_scope_digest, scope.digest)

    def test_scope_from_binding_recomputes_every_field_and_rejects_cross_type(self) -> None:
        binding = _observe_binding()
        scope = MemoryObserveAuthorityScope.from_binding(binding)
        expected = {
            "schema_version": 1,
            "provider": binding.payload["provider"],
            "contract": binding.payload["contract"],
            "memory_scope_digest": binding.payload["memory_scope_digest"],
            "recipient_digest": binding.payload["recipient_digest"],
            "downstream_flow_digest": binding.payload["downstream_flow_digest"],
            "policy_digest": binding.payload["policy_digest"],
            "binding_digest": binding.digest,
        }
        self.assertEqual(scope.payload, expected)

        with self.assertRaises(MemoryOperationAuthorityValidationError):
            MemoryObserveAuthorityScope.from_binding(_recall_binding())  # type: ignore[arg-type]
        with self.assertRaises(MemoryOperationAuthorityValidationError):
            MemoryRecallAuthorityScope.from_binding(binding)  # type: ignore[arg-type]

    def test_scope_rehydration_is_closed_and_fixed_to_its_operation(self) -> None:
        valid = _mutable_payload(MemoryObserveAuthorityScope.from_binding(_observe_binding()))
        invalid_payloads = (
            valid | {"unknown": True},
            {key: value for key, value in valid.items() if key != "recipient_digest"},
            valid | {"provider": dict(valid["provider"]) | {"unknown": True}},
            valid | {"contract": dict(valid["contract"]) | {"unknown": True}},
            valid
            | {
                "provider": dict(valid["provider"])
                | {"capability_name": MEMORY_RECALL_CAPABILITY_NAME}
            },
            valid
            | {
                "provider": dict(valid["provider"])
                | {"provider_id": "ai.branespace.memory.fixture"}
            },
            valid
            | {"contract": dict(valid["contract"]) | {"contract_id": MEMORY_RECALL_CONTRACT_ID}},
            valid | {"binding_digest": "sha256:" + ("A" * 64)},
        )
        for payload in invalid_payloads:
            with (
                self.subTest(payload=payload),
                self.assertRaises(MemoryOperationAuthorityValidationError),
            ):
                MemoryObserveAuthorityScope.from_payload(payload)

        with self.assertRaises(MemoryOperationAuthorityValidationError):
            MemoryRecallAuthorityScope.from_payload(valid)

    def test_digest_helpers_require_the_exact_operation_type(self) -> None:
        observe_binding = _observe_binding()
        recall_binding = _recall_binding()
        observe_scope = MemoryObserveAuthorityScope.from_binding(observe_binding)
        recall_scope = MemoryRecallAuthorityScope.from_binding(recall_binding)

        self.assertEqual(memory_observe_binding_digest(observe_binding), observe_binding.digest)
        self.assertEqual(memory_recall_binding_digest(recall_binding), recall_binding.digest)
        self.assertEqual(
            memory_observe_authority_scope_digest(observe_scope),
            observe_scope.digest,
        )
        self.assertEqual(
            memory_recall_authority_scope_digest(recall_scope),
            recall_scope.digest,
        )
        invalid_calls = (
            (memory_observe_binding_digest, recall_binding),
            (memory_recall_binding_digest, observe_binding),
            (memory_observe_authority_scope_digest, recall_scope),
            (memory_recall_authority_scope_digest, observe_scope),
        )
        for function, value in invalid_calls:
            with (
                self.subTest(function=function.__name__),
                self.assertRaises(MemoryOperationAuthorityValidationError),
            ):
                function(value)  # type: ignore[arg-type]

    def test_domain_exposes_no_open_or_revectorize_authority_class(self) -> None:
        import branespace.kernel.domain.memory.memory_operation_authority as authority

        public_names = {name for name in dir(authority) if not name.startswith("_")}
        self.assertNotIn("MemoryOperationBinding", public_names)
        self.assertNotIn("MemoryOperationAuthorityScope", public_names)
        self.assertFalse(any("revector" in name.lower() for name in public_names))


if __name__ == "__main__":
    unittest.main()
