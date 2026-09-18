from __future__ import annotations

import unittest
from unittest.mock import patch

from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.contracts import (
    sequential_session_metadata as metadata_module,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import freeze_json_like, to_json_compatible
from tests.contract.tools.agent.test_binding_authority import DIGEST
from tests.contract.tools.agent.test_worker_session_v2 import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    function_session_binding,
)
from tests.integration.agents.runs.sequential.execution.test_session_initialization import _binding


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
    def test_each_validation_checks_binding_once_and_preserves_exact_bytes(self):
        for binding in (
            to_json_compatible(_binding().payload),
            function_session_binding(FUNCTION_TOOLS_PROFILE),
            function_session_binding(CONTEXTUAL_FUNCTION_TOOLS_PROFILE),
        ):
            value = _metadata(binding)
            expected_bytes = canonical_json_bytes(value)
            with (
                self.subTest(profile=value["execution_profile"]),
                patch.object(
                    metadata_module,
                    "validate_sequential_agent_run_binding",
                    wraps=metadata_module.validate_sequential_agent_run_binding,
                ) as validate_binding,
            ):
                first = metadata_module.validate_sequential_agent_run_job_metadata(value)
                self.assertEqual(validate_binding.call_count, 1)
                second = metadata_module.validate_sequential_agent_run_job_metadata(first)
                self.assertEqual(validate_binding.call_count, 2)
                self.assertEqual(canonical_json_bytes(first), expected_bytes)
                self.assertEqual(canonical_json_bytes(second), expected_bytes)
                self.assertIsNot(first["binding"], value["binding"])
                self.assertIsNot(second["binding"], first["binding"])

    def test_later_valid_binding_change_requires_its_current_digest(self):
        value = _metadata(function_session_binding())
        first = metadata_module.validate_sequential_agent_run_job_metadata(value)
        value["binding"]["agent_settings_revision"] = "new-settings-revision"
        with self.assertRaisesRegex(
            metadata_module.SequentialAgentSessionMetadataValidationError,
            "binding_digest does not match the Job binding",
        ):
            metadata_module.validate_sequential_agent_run_job_metadata(value)
        value["binding_digest"] = metadata_module.SequentialAgentRunBinding(value["binding"]).digest
        second = metadata_module.validate_sequential_agent_run_job_metadata(value)
        self.assertNotEqual(first["binding_digest"], second["binding_digest"])
        self.assertEqual(second["binding"]["agent_settings_revision"], "new-settings-revision")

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

    def test_parent_metadata_rejection_still_precedes_binding_validation(self):
        value = _metadata(function_session_binding())
        value.update(schema_version=True, binding={})
        with (
            patch.object(
                metadata_module,
                "validate_sequential_agent_run_binding",
                wraps=metadata_module.validate_sequential_agent_run_binding,
            ) as validate_binding,
            self.assertRaisesRegex(
                metadata_module.SequentialAgentSessionMetadataValidationError,
                "schema_version must be 1",
            ),
        ):
            metadata_module.validate_sequential_agent_run_job_metadata(value)
        validate_binding.assert_not_called()

    def test_original_input_mutation_cannot_change_private_binding_snapshot(self):
        for frozen in (False, True):
            value = _metadata(function_session_binding())
            if frozen:
                value = freeze_json_like(value)
            expected_bytes = canonical_json_bytes(value)
            original_digest = metadata_module.sequential_agent_run_binding_digest

            def mutate_original_then_digest(
                binding, *, original=value, is_frozen=frozen, digest=original_digest
            ):
                self.assertIsNot(binding, original["binding"])
                original_tools = original["binding"]["function_tool_bindings"]
                if is_frozen:
                    original_tools._values = ()
                else:
                    original_tools.clear()
                return digest(binding)

            with (
                self.subTest(frozen=frozen),
                patch.object(
                    metadata_module,
                    "sequential_agent_run_binding_digest",
                    side_effect=mutate_original_then_digest,
                ),
            ):
                result = metadata_module.validate_sequential_agent_run_job_metadata(value)
                self.assertEqual(canonical_json_bytes(result), expected_bytes)
            with self.assertRaises(metadata_module.SequentialAgentSessionMetadataValidationError):
                metadata_module.validate_sequential_agent_run_job_metadata(value)


if __name__ == "__main__":
    unittest.main()
