from __future__ import annotations

import hashlib
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.plugin_runtime.registration import RuntimeRegistrationContext
from branespace.app.services.plugin_runtime.requirement_normalization import (
    rematerialize_declaration,
)
from branespace.kernel.domain.agent_tools.authority import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.agent_tools.bindings import SavedToolBinding, SavedToolBindingSet
from branespace.kernel.domain.agents.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES,
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SequentialAgentRunBinding,
    SequentialAgentSessionMetadataValidationError,
    sequential_agent_run_authority_scope,
    sequential_agent_run_job_metadata,
    sequential_function_tool_context_egress_scope,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.session_turns import (
    AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT_DIGEST,
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError
from tests.contract.tools.test_binding_authority import DIGEST, model_scope, typed_binding_payload
from tests.integration.agents.runs.test_sequential_agent_session_initialization import (
    _binding,
    _scope_seed,
)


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
    def test_v2_binding_joins_existing_authority_job_and_delegation_records(self):
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            binding = SequentialAgentRunBinding(function_session_binding(profile))
            seed = replace(_scope_seed(binding), execution_profile=profile)
            delegation = seed.materialize(
                delegation_id=str(uuid4()), job_id=str(uuid4()), run_id=str(uuid4())
            )
            authority = sequential_agent_run_authority_scope(
                initiator=initiator, binding=binding, plan_commitment=seed.plan_commitment
            )
            metadata = sequential_agent_run_job_metadata(
                invocation_id=seed.invocation_id,
                initiator=initiator,
                binding=binding,
                authority_scope=authority,
                delegation_id=delegation.delegation_id,
                delegation_scope_digest=delegation.digest,
                plan_commitment=seed.plan_commitment,
            )
            self.assertEqual(metadata["binding"], binding.payload)
            self.assertEqual(
                validate_recorded_sequential_agent_run_job_metadata(metadata), metadata
            )
            self.assertEqual(metadata["authority_scope_digest"], authority.digest)
            self.assertEqual(delegation.payload["execution_profile"], profile)
            self.assertNotIn(profile, AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES)
            self.assertNotIn(profile, AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES)
            for field, value in (
                ("binding_digest", DIGEST),
                ("agent_provider_plugin_id", "ai.example.other"),
                ("execution_profile", "agent.run.sequential.trusted_host.v1"),
            ):
                with (
                    self.subTest(profile=profile, field=field),
                    self.assertRaises(SequentialAgentSessionMetadataValidationError),
                ):
                    validate_sequential_agent_run_job_metadata(dict(metadata) | {field: value})

    def test_recorded_function_tool_packages_are_closed_and_independent_of_live_admission(self):
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            binding = SequentialAgentRunBinding(function_session_binding(profile))
            seed = replace(_scope_seed(binding), execution_profile=profile)
            initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
            authority = sequential_agent_run_authority_scope(
                initiator=initiator, binding=binding, plan_commitment=seed.plan_commitment
            )
            metadata = sequential_agent_run_job_metadata(
                invocation_id=seed.invocation_id,
                initiator=initiator,
                binding=binding,
                authority_scope=authority,
                delegation_id=str(uuid4()),
                delegation_scope_digest=DIGEST,
                plan_commitment=seed.plan_commitment,
            )
            with patch(
                "branespace.kernel.domain.agents.sequential_session_metadata."
                "agent_run_sequential_contract_digest",
                return_value=DIGEST,
            ):
                with self.assertRaises(SequentialAgentSessionMetadataValidationError):
                    validate_sequential_agent_run_job_metadata(metadata)
                self.assertEqual(
                    validate_recorded_sequential_agent_run_job_metadata(metadata), metadata
                )
            for field, value in (
                ("schema_id", "agent.run.sequential.binding.v1"),
                ("schema_version", 1),
                ("schema_version", True),
                ("agent_worker_handler_facet_id", "agent.run.worker_handler.sequential.v1"),
                ("agent_contract_digest", DIGEST),
                ("agent_runtime_sidecar_contract_digest", DIGEST),
                ("model_contract_digest", DIGEST),
                ("model_runtime_sidecar_contract_digest", DIGEST),
                ("runtime_requirement_digest", DIGEST),
                ("model_authority_scope_schema_id", "model.infer.authority_scope.v1"),
                ("model_authority_scope_digest", DIGEST),
                ("model_provider_id", "other.model"),
                ("model_id", "other-model"),
                ("function_tool_binding_set_digest", DIGEST),
                ("function_tool_bindings", []),
                ("model_tools_authority_scope", {}),
                ("unknown", "extra"),
            ):
                forged = to_json_compatible(metadata)
                forged["binding"][field] = value
                forged["binding_digest"] = (
                    "sha256:"
                    + hashlib.sha256(
                        canonical_json_bytes(
                            {
                                "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
                                "digest_protocol": "agent.run.sequential.binding_digest.v2",
                                "binding": forged["binding"],
                            }
                        )
                    ).hexdigest()
                )
                with (
                    self.subTest(profile=profile, field=field, value=value),
                    self.assertRaises(SequentialAgentSessionMetadataValidationError),
                ):
                    validate_recorded_sequential_agent_run_job_metadata(forged)
            for protocol in ("agent.run.sequential.binding_digest.v1", "unknown"):
                forged = to_json_compatible(metadata)
                forged["binding_digest"] = (
                    "sha256:"
                    + hashlib.sha256(
                        canonical_json_bytes(
                            {
                                "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
                                "digest_protocol": protocol,
                                "binding": forged["binding"],
                            }
                        )
                    ).hexdigest()
                )
                with self.assertRaises(SequentialAgentSessionMetadataValidationError):
                    validate_recorded_sequential_agent_run_job_metadata(forged)

    def test_v3_context_scope_commits_exact_binding_model_and_host_selection_contracts(self):
        scopes = []
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            binding = SequentialAgentRunBinding(function_session_binding(profile))
            scope = sequential_function_tool_context_egress_scope(binding)
            self.assertEqual(
                scope.schema_id, "agent.run.conversation_context_egress_authority_scope.v3"
            )
            self.assertEqual(scope.payload["agent_run_binding_v2_digest"], binding.digest)
            self.assertEqual(
                scope.payload["saved_profile_tool_binding_set_digest"],
                binding.payload["function_tool_binding_set_digest"],
            )
            self.assertEqual(
                scope.payload["model_tools_authority_scope"],
                {
                    "schema_id": binding.payload["model_authority_scope_schema_id"],
                    "canonical_scope": binding.payload["model_tools_authority_scope"],
                    "digest": binding.payload["model_authority_scope_digest"],
                },
            )
            self.assertEqual(
                scope.payload["selection_contract"]["digest"],
                AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
            )
            self.assertEqual(
                scope.payload["artifact_selection_contract"]["digest"],
                AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT_DIGEST,
            )
            changed = SequentialAgentRunBinding(
                dict(binding.payload) | {"agent_settings_revision": str(uuid4())}
            )
            self.assertNotEqual(
                scope.digest, sequential_function_tool_context_egress_scope(changed).digest
            )
            scopes.append(scope.digest)
        self.assertNotEqual(*scopes)
        with self.assertRaises(SequentialAgentSessionMetadataValidationError):
            sequential_function_tool_context_egress_scope(_binding())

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
