from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.app.services.plugin_runtime.registration import RuntimeRegistrationContext
from branespace.app.services.plugin_runtime.requirement_normalization import (
    rematerialize_declaration,
)
from branespace.kernel.domain.agent_tools.authority import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.agent_tools.bindings import SavedToolBinding, SavedToolBindingSet
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES,
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SequentialAgentRunBinding,
    SequentialAgentSessionMetadataValidationError,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError
from tests.contract.tools.test_binding_authority import DIGEST, model_scope, typed_binding_payload
from tests.integration.agents.runs.test_sequential_agent_session_initialization import _binding


def function_session_binding(profile=FUNCTION_TOOLS_PROFILE):
    value = to_json_compatible(_binding().payload)
    bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
    scope = model_scope(bindings, profile)
    requirement = AgentRunSequentialRuntimeRequirementDescriptor(
        provider_id=value["agent_provider_id"],
        provider_plugin_id=value["agent_provider_plugin_id"],
        execution_profile=profile,
    )
    value.update(
        schema_id="agent.run.sequential.binding.v2",
        schema_version=2,
        execution_profile=profile,
        agent_worker_handler_facet_id="agent.run.worker_handler.sequential.v2",
        model_id=scope.payload["model"]["model_id"],
        model_provider_id=scope.payload["provider"]["provider_id"],
        model_provider_plugin_id=scope.payload["provider"]["provider_plugin_id"],
        model_authority_scope_schema_id=scope.schema_id,
        model_authority_scope_digest=scope.digest,
        model_tools_authority_scope=to_json_compatible(scope.payload),
        image_generation_binding=None,
        web_search_binding=None,
        function_tool_bindings=[to_json_compatible(item.payload) for item in bindings.bindings],
        function_tool_binding_set_digest=bindings.digest,
        runtime_requirement_digest=requirement.digest,
    )
    for id_field, digest_field, contract_id, digest in (
        (
            "agent_contract_id",
            "agent_contract_digest",
            profile,
            agent_run_sequential_contract_digest(profile),
        ),
        (
            "agent_runtime_sidecar_contract_id",
            "agent_runtime_sidecar_contract_digest",
            profile,
            agent_run_sequential_contract_digest(profile),
        ),
        (
            "model_contract_id",
            "model_contract_digest",
            requirement.payload["model_contract_id"],
            requirement.payload["model_contract_digest"],
        ),
        (
            "model_runtime_sidecar_contract_id",
            "model_runtime_sidecar_contract_digest",
            requirement.payload["model_contract_id"],
            requirement.payload["model_contract_digest"],
        ),
    ):
        value[id_field] = contract_id
        value[digest_field] = digest
    return value


class FunctionToolSessionV2Tests(unittest.TestCase):
    def test_worker_declaration_requires_explicit_leaf_opt_in_and_cannot_downgrade_it(self):
        context = RuntimeRegistrationContext(plugin_id="ai.example.agent")
        context.provide_capability(
            provider_id="ai.example.agent.default", capability_name="agent.run", risk_class="high"
        )
        arguments = dict(
            provider_id="ai.example.agent.default",
            execution_profile=FUNCTION_TOOLS_PROFILE,
            staged_module_name="worker",
            handler_name="handle",
        )
        with self.assertRaises(CapabilityRegistrationError):
            context.declare_agent_run_worker_handler(**arguments)
        with self.assertRaises(CapabilityRegistrationError):
            context.declare_agent_run_worker_handler(
                **arguments, host_derived_tool_leaf_requirements=1
            )
        context.declare_agent_run_worker_handler(
            **arguments, host_derived_tool_leaf_requirements=True
        )
        (declaration,) = context.agent_run_sequential_worker_declarations
        self.assertEqual(
            rematerialize_declaration(declaration).payload["host_derived_tool_leaf_requirements"],
            True,
        )
        with self.assertRaises(ValueError):
            replace(declaration, host_derived_tool_leaf_requirements=False)
        with self.assertRaises(ValueError):
            rematerialize_declaration(
                replace(declaration, execution_profile="agent.run.sequential.trusted_host.v1")
            )

    def test_v1_worker_declaration_omits_v2_opt_in_field(self):
        context = RuntimeRegistrationContext(plugin_id="ai.example.agent")
        context.provide_capability(
            provider_id="ai.example.agent.default", capability_name="agent.run", risk_class="high"
        )
        context.declare_agent_run_worker_handler(
            provider_id="ai.example.agent.default",
            execution_profile="agent.run.sequential.trusted_host.v1",
            staged_module_name="worker",
            handler_name="handle",
        )
        (declaration,) = context.agent_run_sequential_worker_declarations
        self.assertNotIn(
            "host_derived_tool_leaf_requirements", rematerialize_declaration(declaration).payload
        )

    def test_both_explicit_profiles_parse_without_publishing_live_defaults(self):
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            binding = SequentialAgentRunBinding(function_session_binding(profile))
            self.assertEqual(binding.payload["schema_version"], 2)
            self.assertNotIn(profile, AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES)
            self.assertTrue(binding.digest.startswith("sha256:"))

    def test_outer_scope_package_worker_and_root_substitution_fail_closed(self):
        for change in (
            {"schema_id": "agent.run.sequential.binding.v1"},
            {"schema_version": True},
            {"agent_worker_handler_facet_id": "agent.run.worker_handler.sequential.v1"},
            {"model_contract_id": "model.infer.v1"},
            {"model_id": "substituted-model"},
            {"model_authority_scope_schema_id": "model.infer.authority_scope.v1"},
            {"model_authority_scope_digest": DIGEST},
            {"function_tool_binding_set_digest": DIGEST},
        ):
            with (
                self.subTest(change=change),
                self.assertRaises(SequentialAgentSessionMetadataValidationError),
            ):
                SequentialAgentRunBinding(function_session_binding() | change)

    def test_old_binding_bytes_and_digest_are_unchanged_and_reject_v2_fields(self):
        previous = _binding()
        self.assertEqual(SequentialAgentRunBinding(previous.payload).digest, previous.digest)
        with self.assertRaises(SequentialAgentSessionMetadataValidationError):
            SequentialAgentRunBinding(dict(previous.payload) | {"function_tool_bindings": []})

    def test_v2_runtime_requirement_keeps_existing_roles_and_exact_leaf_opt_in(self):
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            requirement = AgentRunSequentialRuntimeRequirementDescriptor(
                provider_id="fixture.agent",
                provider_plugin_id="fixture.agent",
                execution_profile=profile,
            ).payload
            self.assertEqual(requirement["tool_leaf_consumer_mode"], "finite_run_bound")
            self.assertEqual(
                requirement["worker_handler_facet_id"], "agent.run.worker_handler.sequential.v2"
            )
            self.assertEqual(requirement["image_generation_contract_id"], "image.generate.v2")
            self.assertEqual(requirement["web_search_contract_id"], "web.search.v1")
            self.assertEqual(requirement["computer_minimum_participants"], 1)


if __name__ == "__main__":
    unittest.main()
