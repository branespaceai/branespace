from __future__ import annotations

import hashlib
import json
import unittest
from copy import deepcopy

from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_DIGEST_PROTOCOL,
    AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    AgentRunSequentialRequirementValidationError,
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_runtime_requirement_digest,
    validate_agent_run_sequential_runtime_requirement_payload,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

PROVIDER_ID = "ai.example.agent.sequential"
PLUGIN_ID = "ai.example.agent"
EXPECTED_REQUIREMENT_DIGEST = (
    "sha256:5e8632ada70a37e51e0fcddaa35fa7674b4f329f25ad332163de9a3c8ed110f1"
)
EXPECTED_TOOLS_V4_REQUIREMENT_DIGEST = (
    "sha256:847846539a54e38963f7c25f6dc45f3e82e0b4c7370136674aad5dc963471d15"
)
EXPECTED_CONTEXTUAL_TOOLS_V5_REQUIREMENT_DIGEST = (
    "sha256:b8a5c69456a603fe0feb854e8946a1dbef4c1e904a8081b19e32cd2cc34b8531"
)


class SequentialAgentRuntimeRequirementTests(unittest.TestCase):
    def test_host_materializes_the_exact_closed_requirement_and_digest(self) -> None:
        requirement = AgentRunSequentialRuntimeRequirementDescriptor(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
        )
        payload = to_json_compatible(requirement.payload)

        self.assertEqual(payload["schema_id"], AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_SCHEMA_ID)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(
            payload["execution_profile"],
            AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        )
        self.assertEqual(payload["memory_modes"], ["disabled", "bound"])
        self.assertEqual(payload["memory_recall_minimum_participants"], 0)
        self.assertEqual(payload["memory_recall_maximum_participants"], 1)
        self.assertEqual(payload["memory_observe_minimum_participants"], 0)
        self.assertEqual(payload["memory_observe_maximum_participants"], 1)
        self.assertEqual(payload["maximum_active_callbacks"], 1)
        self.assertIs(payload["sequential_callbacks"], True)
        self.assertEqual(payload["restart_resumption"], "forbidden")
        self.assertEqual(payload["provider_selected_routing"], "forbidden")
        self.assertEqual(payload["child_agents"], "forbidden")
        self.assertEqual(
            payload["worker_handler_facet_id"],
            AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
        )
        self.assertEqual(
            [item["platform_family"] for item in payload["accepted_computer_contracts"]],
            ["posix", "windows"],
        )
        self.assertEqual(requirement.digest, EXPECTED_REQUIREMENT_DIGEST)
        self.assertEqual(
            agent_run_sequential_runtime_requirement_digest(payload),
            EXPECTED_REQUIREMENT_DIGEST,
        )

    def test_digest_is_independently_reproduced_from_the_normative_envelope(self) -> None:
        requirement = AgentRunSequentialRuntimeRequirementDescriptor(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
        )
        envelope = {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_DIGEST_PROTOCOL,
            "runtime_requirement": to_json_compatible(requirement.payload),
        }
        canonical = json.dumps(
            envelope,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

        self.assertEqual(
            "sha256:" + hashlib.sha256(canonical).hexdigest(),
            EXPECTED_REQUIREMENT_DIGEST,
        )

    def test_every_field_and_computer_contract_order_are_host_fixed(self) -> None:
        requirement = AgentRunSequentialRuntimeRequirementDescriptor(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
        )
        exact = to_json_compatible(requirement.payload)
        for field_name in tuple(exact):
            mutated = deepcopy(exact)
            mutated.pop(field_name)
            with (
                self.subTest(missing=field_name),
                self.assertRaises(AgentRunSequentialRequirementValidationError),
            ):
                validate_agent_run_sequential_runtime_requirement_payload(mutated)

        reordered = deepcopy(exact)
        reordered["accepted_computer_contracts"].reverse()
        with self.assertRaises(AgentRunSequentialRequirementValidationError):
            validate_agent_run_sequential_runtime_requirement_payload(reordered)

        unknown = deepcopy(exact)
        unknown["provider_id"] = PROVIDER_ID
        with self.assertRaises(AgentRunSequentialRequirementValidationError):
            validate_agent_run_sequential_runtime_requirement_payload(unknown)

    def test_live_tool_profiles_have_exact_pinned_requirement_digests(self) -> None:
        for profile, expected_digest in (
            (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
                EXPECTED_TOOLS_V4_REQUIREMENT_DIGEST,
            ),
            (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
                EXPECTED_CONTEXTUAL_TOOLS_V5_REQUIREMENT_DIGEST,
            ),
        ):
            with self.subTest(profile=profile):
                requirement = AgentRunSequentialRuntimeRequirementDescriptor(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PLUGIN_ID,
                    execution_profile=profile,
                )
                self.assertEqual(requirement.digest, expected_digest)
                self.assertEqual(
                    requirement.payload["image_generation_contract_id"], "image.generate.v2"
                )

    def test_recorded_conversation_profiles_are_not_live_admission_profiles(self) -> None:
        self.assertEqual(
            AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES,
            frozenset(
                {
                    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
                    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
                    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
                    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
                }
            ),
        )
        retained = (
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
        )
        self.assertTrue(set(retained).issubset(AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES))
        for profile in retained:
            with (
                self.subTest(profile=profile),
                self.assertRaises(AgentRunSequentialRequirementValidationError),
            ):
                AgentRunSequentialRuntimeRequirementDescriptor(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PLUGIN_ID,
                    execution_profile=profile,
                )


if __name__ == "__main__":
    unittest.main()
