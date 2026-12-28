from __future__ import annotations

import inspect
import unittest
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
    agent_run_memory_aware_authority_scope_digest,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
    agent_run_memory_aware_binding_digest,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AgentRunMemoryAwareContractValidationError,
)
from tests.support.agents.runs.bindings import (
    _authority,
    _binding,
    _digest,
    _observe_binding,
    _payload,
    _recall_binding,
)

_AGENT_PLUGIN_ID = "ai.example.agent"
_MODEL_PLUGIN_ID = "ai.example.model"
_MODEL_ID = "fixture:model-v1"


class _StringSubclass(str):
    pass


class _ListSubclass(list[Any]):
    pass


class _DictSubclass(dict[str, Any]):
    pass


class MemoryAwareAgentRunBindingValidationTests(unittest.TestCase):
    def _assert_invalid_binding(self, case: str, candidate: dict[str, Any]) -> None:
        with (
            self.subTest(case=case),
            self.assertRaises(AgentRunMemoryAwareContractValidationError),
        ):
            AgentRunMemoryAwareBinding.from_payload(candidate)

    def test_closed_top_provider_and_memory_entry_shapes_reject_drift(self) -> None:
        binding = _binding(recall_count=1)
        self._assert_invalid_binding("unknown field", _payload(binding) | {"unknown": True})
        missing = _payload(binding)
        del missing["runtime_requirement_digest"]
        self._assert_invalid_binding("missing runtime requirement", missing)

        for provider, field, value in (
            ("agent_provider", "agent_run_contract_digest", _digest("forbidden-sidecar")),
            ("model_provider", "contract_sidecar", {}),
            ("agent_provider", "runtime_artifact_revision", None),
            ("model_provider", "runtime_artifact_revision", "sha256:" + ("A" * 64)),
        ):
            candidate = _payload(binding)
            candidate[provider][field] = value
            self._assert_invalid_binding(f"{provider}.{field}", candidate)

        for field, value in (
            ("unknown", True),
            ("binding_digest", _digest("wrong-memory-binding")),
            ("authority_scope_digest", _digest("wrong-memory-scope")),
        ):
            candidate = _payload(binding)
            candidate["memory_recall_providers"][0][field] = value
            self._assert_invalid_binding(f"memory entry {field}", candidate)

        candidate = _payload(binding)
        memory_provider = candidate["memory_recall_providers"][0]["binding"]["provider"]
        memory_provider["runtime_artifact_revision"] = None
        self._assert_invalid_binding("missing memory artifact", candidate)
        for field, value in (
            ("runtime_requirement_digest", "sha256:" + ("A" * 64)),
            ("model_authority_scope_digest", _digest("wrong-model-scope")),
        ):
            self._assert_invalid_binding(field, _payload(binding) | {field: value})

    def test_exact_scalar_types_and_bounded_identities_are_enforced(self) -> None:
        binding = _binding()
        cyclic: list[Any] = []
        cyclic.append(cyclic)
        self._assert_invalid_binding("dict subclass", _DictSubclass(_payload(binding)))
        for case, field, value in (
            ("boolean version", "schema_version", True),
            ("model id subclass", "selected_model_id", _StringSubclass(_MODEL_ID)),
            ("long model id", "selected_model_id", "m" * 256),
            ("terminal scope mismatch", "selected_model_id", "fixture:other-model"),
            ("recall tuple", "memory_recall_providers", ()),
            ("recall list subclass", "memory_recall_providers", _ListSubclass()),
            ("recall cycle", "memory_recall_providers", cyclic),
        ):
            self._assert_invalid_binding(case, _payload(binding) | {field: value})

        candidate = _payload(binding)
        candidate["agent_provider"] = _DictSubclass(candidate["agent_provider"])
        self._assert_invalid_binding("agent dict subclass", candidate)
        for case, provider_id in (("uppercase", "Agent.Provider"), ("long", "a." + ("b" * 254))):
            candidate = _payload(binding)
            candidate["agent_provider"]["provider_id"] = provider_id
            self._assert_invalid_binding(f"{case} agent id", candidate)

        candidate = _payload(binding)
        candidate["model_provider"]["provider_plugin_id"] = _StringSubclass(_MODEL_PLUGIN_ID)
        self._assert_invalid_binding("model plugin id subclass", candidate)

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


class MemoryAwareAgentRunAuthorityScopeTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
