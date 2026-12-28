from __future__ import annotations

import unittest
from uuid import uuid4

from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    SequentialAgentSessionMetadataValidationError,
    sequential_function_tool_context_egress_scope,
    sequential_function_tool_context_egress_scope_v4,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FUNCTION_TOOLS_PROFILE,
    FunctionToolContextEgressAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding,
)

from .test_binding_authority import DIGEST, model_scope, typed_binding_payload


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
    def test_v3_and_v4_scope_forms_are_closed_and_validate_before_projection(self):
        binding = SequentialAgentRunBinding(function_session_binding())
        for helper, current_field, foreign_field in (
            (
                sequential_function_tool_context_egress_scope,
                "agent_run_binding_v2_digest",
                "agent_run_disclosure_binding_v1_digest",
            ),
            (
                sequential_function_tool_context_egress_scope_v4,
                "agent_run_disclosure_binding_v1_digest",
                "agent_run_binding_v2_digest",
            ),
        ):
            scope = helper(binding)
            payload = to_json_compatible(scope.payload)
            swapped = dict(payload)
            del swapped[current_field]
            swapped[foreign_field] = DIGEST
            for invalid in (
                payload | {"unknown": DIGEST},
                payload | {foreign_field: DIGEST},
                swapped,
                payload | {"schema_version": 7 - payload["schema_version"]},
                payload | {"schema_version": True},
                payload | {current_field: None},
            ):
                with (
                    self.subTest(schema=scope.schema_id, invalid=invalid.keys()),
                    self.assertRaises(AgentToolContractValidationError),
                ):
                    FunctionToolContextEgressAuthorityScope(invalid)
        with self.assertRaises(SequentialAgentSessionMetadataValidationError):
            sequential_function_tool_context_egress_scope_v4(_binding())
        for change in ({"host_generation_id": str(uuid4())}, {"host_generation_id": "invalid"}):
            with self.assertRaises(SequentialAgentSessionMetadataValidationError):
                sequential_function_tool_context_egress_scope_v4(
                    SequentialAgentRunBinding(dict(binding.payload) | change)
                )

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


if __name__ == "__main__":
    unittest.main()
