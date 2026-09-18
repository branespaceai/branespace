from __future__ import annotations

import hashlib
import json
import unittest
from dataclasses import FrozenInstanceError
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_ACCEPTED_BASE_BLOCK_REGISTRATION_ATTEMPTS,
    AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS,
    AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_RECALL_CALLBACK_ATTEMPTS,
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_FIELDS,
    AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_ID,
    AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_OBSERVE_MINIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_MINIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
    AgentRunMemoryAwareContractValidationError,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
    agent_run_memory_aware_runtime_requirement_digest,
    validate_agent_run_memory_aware_runtime_requirement_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID,
)

MEMORY_AWARE_RUNTIME_REQUIREMENT_DIGEST = (
    "sha256:769ae39b9eb7adc8e7be07d73cfbf53c88ed620be1c70724b0ebba6383d2a8e2"
)
MODEL_ONLY_RUNTIME_REQUIREMENT_DIGEST = (
    "sha256:e3d0f7585205bbd27f4e6d81e4f9f7857c22679720089042b970d7a893339057"
)


class MemoryAwareAgentRunRequirementIdentityTests(unittest.TestCase):
    def test_accepted_memory_aware_identities_are_exact(self) -> None:
        self.assertEqual(
            AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            "agent.run.single_move.memory_aware.v1",
        )
        self.assertEqual(
            AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
            "agent.run.memory_aware.binding.v1",
        )
        self.assertEqual(
            AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_ID,
            "agent.run.memory_aware.runtime_requirement.v1",
        )
        self.assertEqual(
            AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
            "agent.run.memory_aware.authority_scope.v1",
        )
        self.assertEqual(
            AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID,
            "agent.run.memory_aware.job_metadata.v1",
        )
        self.assertEqual(
            AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_ID,
            "agent.run.memory_aware.move_metadata.v1",
        )
        self.assertEqual(
            AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID,
            "agent.run.memory_aware.model_inference_intent.v1",
        )
        self.assertEqual(
            AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_ID,
            "agent.run.memory_aware.failure_closure.v1",
        )
        self.assertEqual(
            AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
            "agent.run.memory_recall_provider",
        )
        self.assertEqual(
            AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
            "agent.run.memory_observe_provider",
        )
        self.assertEqual(
            AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
            "kernel.agent.move.memory_selection.recorded",
        )

    def test_model_only_identity_and_golden_digest_are_unchanged(self) -> None:
        descriptor = AgentRunModelRequirementDescriptor(
            provider_id="ai.example.agent.default",
            provider_plugin_id="ai.example.agent",
        )

        self.assertEqual(AGENT_RUN_EXECUTION_PROFILE, "agent.run.single_move.model_only.v1")
        self.assertEqual(
            AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID,
            "agent.run.runtime_requirement.v1",
        )
        self.assertEqual(descriptor.digest, MODEL_ONLY_RUNTIME_REQUIREMENT_DIGEST)


class MemoryAwareAgentRunRequirementDescriptorTests(unittest.TestCase):
    def test_descriptor_materializes_exact_closed_payload_and_rematerializes(self) -> None:
        descriptor = requirement_descriptor()

        self.assertEqual(
            frozenset(descriptor.payload),
            AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_FIELDS,
        )
        self.assertEqual(descriptor.payload, golden_requirement_payload())
        self.assertEqual(
            AgentRunMemoryAwareRuntimeRequirementDescriptor.from_payload(descriptor.payload),
            descriptor,
        )
        self.assertEqual(
            validate_agent_run_memory_aware_runtime_requirement_payload(descriptor.payload),
            descriptor.payload,
        )

    def test_descriptor_fixes_role_multiplicity_and_callback_limits(self) -> None:
        payload = requirement_descriptor().payload

        self.assertEqual(
            payload["memory_recall_minimum_participants"],
            AGENT_RUN_MEMORY_RECALL_MINIMUM_PARTICIPANTS,
        )
        self.assertEqual(
            payload["memory_recall_maximum_participants"],
            AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
        )
        self.assertEqual(
            payload["memory_observe_minimum_participants"],
            AGENT_RUN_MEMORY_OBSERVE_MINIMUM_PARTICIPANTS,
        )
        self.assertEqual(
            payload["memory_observe_maximum_participants"],
            AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
        )
        self.assertEqual(
            payload["accepted_base_block_registration_attempts"],
            AGENT_RUN_MEMORY_AWARE_ACCEPTED_BASE_BLOCK_REGISTRATION_ATTEMPTS,
        )
        self.assertEqual(
            payload["accepted_bound_recall_callback_attempts"],
            AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_RECALL_CALLBACK_ATTEMPTS,
        )
        self.assertEqual(
            payload["accepted_bound_model_callback_attempts"],
            AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS,
        )

    def test_descriptor_and_payload_are_immutable_and_own_their_snapshot(self) -> None:
        source = golden_requirement_payload()
        descriptor = AgentRunMemoryAwareRuntimeRequirementDescriptor.from_payload(source)
        source["provider_id"] = "ai.example.agent.changed"

        self.assertEqual(descriptor.provider_id, "ai.example.agent.memory_aware")
        self.assertEqual(
            descriptor.payload["provider_id"],
            "ai.example.agent.memory_aware",
        )
        with self.assertRaises(FrozenInstanceError):
            descriptor.provider_id = "ai.example.agent.changed"
        with self.assertRaises(TypeError):
            descriptor.payload["provider_id"] = "ai.example.agent.changed"

    def test_closed_payload_rejects_missing_and_extra_fields(self) -> None:
        payload = golden_requirement_payload()
        missing = dict(payload)
        del missing["memory_recall_role"]
        extra = {**payload, "move_limit": None}

        for candidate in (missing, extra):
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareRuntimeRequirementDescriptor.from_payload(candidate)

    def test_fixed_fields_reject_drift_and_wrong_types_including_bool(self) -> None:
        payload = golden_requirement_payload()
        mutations = (
            {**payload, "schema_id": "agent.run.runtime_requirement.v1"},
            {**payload, "schema_version": True},
            {**payload, "execution_profile": "agent.run.single_move.model_only.v1"},
            {**payload, "required_model_role": "agent.run.other_provider"},
            {**payload, "required_model_capability": "model.embed"},
            {**payload, "memory_recall_role": "agent.run.memory_observe_provider"},
            {**payload, "memory_recall_capability": "memory.observe"},
            {**payload, "memory_recall_minimum_participants": False},
            {**payload, "memory_recall_maximum_participants": 65},
            {**payload, "memory_observe_role": "agent.run.memory_recall_provider"},
            {**payload, "memory_observe_capability": "memory.recall"},
            {**payload, "memory_observe_minimum_participants": False},
            {**payload, "memory_observe_maximum_participants": 65},
            {**payload, "accepted_base_block_registration_attempts": True},
            {**payload, "accepted_bound_recall_callback_attempts": 0},
            {**payload, "accepted_bound_model_callback_attempts": 2},
        )

        for mutation in mutations:
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareRuntimeRequirementDescriptor.from_payload(mutation)

    def test_provider_identities_are_bounded_exact_builtin_identifiers(self) -> None:
        class TextSubclass(str):
            pass

        payload = golden_requirement_payload()
        mutations = (
            {**payload, "provider_id": " Agent.Provider "},
            {**payload, "provider_plugin_id": "ai.example-agent"},
            {**payload, "provider_id": "a." + ("b" * 254)},
            {**payload, "provider_id": TextSubclass("ai.example.agent")},
        )

        for mutation in mutations:
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                AgentRunMemoryAwareRuntimeRequirementDescriptor.from_payload(mutation)

    def test_golden_digest_is_exact_and_uses_canonical_payload(self) -> None:
        descriptor = requirement_descriptor()

        self.assertEqual(
            independent_digest(descriptor.payload),
            MEMORY_AWARE_RUNTIME_REQUIREMENT_DIGEST,
        )
        self.assertEqual(descriptor.digest, MEMORY_AWARE_RUNTIME_REQUIREMENT_DIGEST)
        self.assertEqual(
            agent_run_memory_aware_runtime_requirement_digest(descriptor),
            MEMORY_AWARE_RUNTIME_REQUIREMENT_DIGEST,
        )


def requirement_descriptor() -> AgentRunMemoryAwareRuntimeRequirementDescriptor:
    return AgentRunMemoryAwareRuntimeRequirementDescriptor(
        provider_id="ai.example.agent.memory_aware",
        provider_plugin_id="ai.example.agent",
    )


def golden_requirement_payload() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.memory_aware.runtime_requirement.v1",
        "schema_version": 1,
        "provider_id": "ai.example.agent.memory_aware",
        "provider_plugin_id": "ai.example.agent",
        "execution_profile": "agent.run.single_move.memory_aware.v1",
        "required_model_role": "agent.run.model_provider",
        "required_model_capability": "model.infer",
        "memory_recall_role": "agent.run.memory_recall_provider",
        "memory_recall_capability": "memory.recall",
        "memory_recall_minimum_participants": 0,
        "memory_recall_maximum_participants": 64,
        "memory_observe_role": "agent.run.memory_observe_provider",
        "memory_observe_capability": "memory.observe",
        "memory_observe_minimum_participants": 0,
        "memory_observe_maximum_participants": 64,
        "accepted_base_block_registration_attempts": 1,
        "accepted_bound_recall_callback_attempts": 1,
        "accepted_bound_model_callback_attempts": 1,
    }


def independent_digest(payload: Any) -> str:
    encoded = json.dumps(
        dict(payload),
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


if __name__ == "__main__":
    unittest.main()
