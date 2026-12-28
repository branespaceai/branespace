from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_ID,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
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


if __name__ == "__main__":
    unittest.main()
