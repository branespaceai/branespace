from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.contracts import (
    sequential_session_metadata as metadata_module,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.contract.tools.agent.test_binding_authority import DIGEST
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding


def _metadata(binding):
    return {
        "schema_id": metadata_module.SEQUENTIAL_AGENT_RUN_JOB_METADATA_SCHEMA_ID,
        "schema_version": 1,
        "invocation_id": "00000000-0000-4000-8000-000000000001",
        "initiator": AgentRunInitiator.for_local_operator(command_origin="local.cli").payload,
        "agent_provider_id": binding["agent_provider_id"],
        "agent_provider_plugin_id": binding["agent_provider_plugin_id"],
        "execution_profile": binding["execution_profile"],
        "binding": binding,
        "binding_digest": metadata_module.SequentialAgentRunBinding(binding).digest,
        "authority_scope_schema_id": metadata_module.SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
        "authority_scope_digest": DIGEST,
        "delegation_id": "00000000-0000-4000-8000-000000000002",
        "delegation_scope_digest": DIGEST,
        "plan_commitment": "hmac-sha256:" + "a" * 64,
        "payload_persisted": False,
        "response_data_persisted": False,
    }


class SequentialJobMetadataSingleBindingValidationTests(unittest.TestCase):
    def test_malformed_binding_keeps_constructor_rejection_before_digest_mismatch(self):
        original = _metadata(function_session_binding())
        changes = (
            (("schema_version",), True),
            (("computer_binding", "policy_digest"), "not-a-digest"),
            (("function_tool_bindings",), []),
            (("model_tools_authority_scope",), {}),
            (("image_generation_binding",), {"invalid": "binding"}),
        )
        for path, replacement in changes:
            value = to_json_compatible(original)
            target = value["binding"]
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = replacement
            value["binding_digest"] = "also-invalid"
            with self.subTest(path=path):
                with self.assertRaises(
                    metadata_module.SequentialAgentSessionMetadataValidationError
                ) as expected:
                    metadata_module.SequentialAgentRunBinding(value["binding"])
                with self.assertRaises(
                    metadata_module.SequentialAgentSessionMetadataValidationError
                ) as actual:
                    metadata_module.validate_sequential_agent_run_job_metadata(value)
                self.assertEqual(str(actual.exception), str(expected.exception))


if __name__ == "__main__":
    unittest.main()
