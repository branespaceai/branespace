from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
    AgentRunModelRequirementDescriptor,
    agent_run_runtime_requirement_digest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_AGENT_PROVIDER_ROLE,
    AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_BINDING_SCHEMA_ID,
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_FAILURE_CLOSED_EVENT_TYPE,
    AGENT_RUN_FAILURE_CLOSURE_SCHEMA_ID,
    AGENT_RUN_JOB_METADATA_SCHEMA_ID,
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_RECORDED_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_ID,
    AGENT_RUN_MODEL_PROVIDER_ROLE,
    AGENT_RUN_MOVE_METADATA_SCHEMA_ID,
    AGENT_RUN_MOVE_TYPE,
    AGENT_RUN_PROVIDER_RESULT_SCHEMA_ID,
    AGENT_RUN_REQUEST_SCHEMA_ID,
    AGENT_RUN_RESPONSE_SCHEMA_ID,
    AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID,
    CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE,
    AgentRunContractValidationError,
)
from tests.support.agents.runs.contracts import (
    RUNTIME_REQUIREMENT_DIGEST,
    golden_runtime_requirement_payload,
    independent_digest,
)


class AgentRunGoldenDigestTests(unittest.TestCase):
    def test_runtime_requirement_golden_digest_is_exact(self) -> None:
        payload = golden_runtime_requirement_payload()
        requirement = AgentRunModelRequirementDescriptor.from_payload(payload)
        self.assertEqual(requirement.payload, payload)
        self.assertEqual(independent_digest(payload), RUNTIME_REQUIREMENT_DIGEST)
        self.assertEqual(requirement.digest, RUNTIME_REQUIREMENT_DIGEST)
        self.assertEqual(
            agent_run_runtime_requirement_digest(requirement), RUNTIME_REQUIREMENT_DIGEST
        )


class AgentRunIdentityAndValueObjectTests(unittest.TestCase):
    def test_accepted_contract_identities_are_exact(self) -> None:
        self.assertEqual(AGENT_RUN_CAPABILITY_NAME, "agent.run")
        self.assertEqual(AGENT_RUN_EXECUTION_PROFILE, "agent.run.single_move.model_only.v1")
        self.assertEqual(AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID, "agent.run.authority_scope.v1")
        self.assertEqual(AGENT_RUN_BINDING_SCHEMA_ID, "agent.run.binding.v1")
        self.assertEqual(
            AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID,
            "agent.run.runtime_requirement.v1",
        )
        self.assertEqual(AGENT_RUN_REQUEST_SCHEMA_ID, "agent.run.request.v1")
        self.assertEqual(AGENT_RUN_PROVIDER_RESULT_SCHEMA_ID, "agent.run.provider_result.v1")
        self.assertEqual(AGENT_RUN_RESPONSE_SCHEMA_ID, "agent.run.response.v1")
        self.assertEqual(AGENT_RUN_JOB_METADATA_SCHEMA_ID, "agent.run.job_metadata.v1")
        self.assertEqual(AGENT_RUN_MOVE_METADATA_SCHEMA_ID, "agent.run.move_metadata.v1")
        self.assertEqual(
            AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_ID,
            "agent.run.model_inference_intent.v1",
        )
        self.assertEqual(AGENT_RUN_FAILURE_CLOSURE_SCHEMA_ID, "agent.run.failure_closure.v1")
        self.assertEqual(AGENT_RUN_JOB_TYPE, "agent.run.v1")
        self.assertEqual(AGENT_RUN_MOVE_TYPE, "agent.run.model_inference.v1")
        self.assertEqual(AGENT_RUN_AGENT_PROVIDER_ROLE, "agent.run.agent_provider")
        self.assertEqual(AGENT_RUN_MODEL_PROVIDER_ROLE, "agent.run.model_provider")
        self.assertEqual(AGENT_RUN_EVENT_SOURCE, "kernel.agent.runtime")
        self.assertEqual(
            AGENT_RUN_MODEL_INFERENCE_INTENT_RECORDED_EVENT_TYPE,
            "kernel.agent.move.model_inference.intent_recorded",
        )
        self.assertEqual(
            AGENT_RUN_FAILURE_CLOSED_EVENT_TYPE,
            "kernel.agent.run.failure_closed",
        )
        self.assertEqual(
            CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE,
            "core.move.attempted_model_inference",
        )

    def test_initiator_contract_rejects_mixed_or_spoofed_authority(self) -> None:
        local = dict(AgentRunInitiator.for_local_operator(command_origin="local.http").payload)
        plugin = dict(AgentRunInitiator.for_plugin("ai.example.caller").payload)
        mutations = (
            {**local, "actor_id": "ai.example.caller"},
            {**local, "caller_plugin_id": "ai.example.caller"},
            {**local, "authority_mode": "scoped_grant"},
            {**local, "command_origin": "plugin.runtime"},
            {**plugin, "actor_id": "other.plugin"},
            {**plugin, "caller_plugin_id": None},
            {**plugin, "command_origin": "local.http"},
            {**plugin, "authority_mode": "direct_command"},
        )
        for mutation in mutations:
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(AgentRunContractValidationError),
            ):
                AgentRunInitiator.from_payload(mutation)


if __name__ == "__main__":
    unittest.main()
