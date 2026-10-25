from __future__ import annotations

import hashlib
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
    rematerialize_declaration,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES,
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    SequentialAgentSessionMetadataValidationError,
    sequential_agent_run_authority_scope,
    sequential_agent_run_job_metadata,
    sequential_function_tool_context_egress_scope,
    sequential_function_tool_context_egress_scope_v4,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sessions import history_contracts
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT_DIGEST,
    CONVERSATION_HISTORY_SELECTION_DIGEST,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
    FunctionToolContextEgressAuthorityScope,
    ModelToolsAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding,
    _scope_seed,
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
    def test_v2_binding_joins_existing_authority_job_and_delegation_records(self):
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
        for profile in (
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        ):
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
        for profile in (
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        ):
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
                "branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata."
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
        for profile in (
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        ):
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
                CONVERSATION_HISTORY_SELECTION_DIGEST,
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

    def test_pre_public_cutover_binding_and_scope_bytes_match_current_packages(self):
        # ADR-159 / 2026-10-25: fresh Profiles bind the revised model packages
        # and context-selection contract; no old grants or stored facts migrate.
        vectors = (
            (
                FUNCTION_TOOLS_PROFILE,
                "226cef5c35d09a97813314e46722023aa0939651780a77d8882a515c408831fd",
                "c35ae6f0fec2f282ead4a218a977648ad7b5267ee39417b50ad48935ce9c4c5b",
                "2f27ba97743694b8f6cc000195b25ad1b0b9aaebe90225543c1154a01605ae7f",
            ),
            (
                CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
                "7eccd702b82beff16e4a724b47709f09a4bf76e23ec1465331b5bf19dd1b06df",
                "a1db905e670d9f845ec0ba3928b2bb3d50d44490c5ca6006ffb30de84c6d4f64",
                "628e10cde6563e177ddfd31841d0a7d5e86f2301425ec76dde570cb5f69027d4",
            ),
        )
        for profile, binding_digest, scope_digest, payload_digest in vectors:
            with self.subTest(profile=profile):
                binding = SequentialAgentRunBinding(function_session_binding(profile))
                scope = sequential_function_tool_context_egress_scope(binding)
                self.assertEqual(binding.digest, "sha256:" + binding_digest)
                self.assertEqual(scope.digest, "sha256:" + scope_digest)
                self.assertEqual(
                    hashlib.sha256(canonical_json_bytes(scope.payload)).hexdigest(),
                    payload_digest,
                )
                self.assertEqual(
                    FunctionToolContextEgressAuthorityScope(scope.payload).schema_id,
                    "agent.run.conversation_context_egress_authority_scope.v3",
                )

    def test_v4_disclosure_projection_omits_exactly_three_transient_handles(self):
        for profile in (
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        ):
            binding = SequentialAgentRunBinding(function_session_binding(profile))
            before = to_json_compatible(binding.payload)
            expected = to_json_compatible(binding.payload)
            del expected["host_generation_id"]
            del expected["computer_binding"]["host_generation_id"]
            del expected["computer_binding"]["resource_reference"]
            digest = (
                "sha256:"
                + hashlib.sha256(
                    canonical_json_bytes(
                        {
                            "canonical_json_protocol": "branespace.canonical_json.v1",
                            "digest_protocol": "agent.run.function_tool_disclosure_binding.v1",
                            "binding": expected,
                        }
                    )
                ).hexdigest()
            )
            old = sequential_function_tool_context_egress_scope(binding)
            scope = sequential_function_tool_context_egress_scope_v4(binding)
            old_payload = to_json_compatible(old.payload)
            del old_payload["agent_run_binding_v2_digest"]
            old_payload.update(schema_version=4, agent_run_disclosure_binding_v1_digest=digest)
            old_payload["history_disclosure"] = {
                "class": history_contracts.CONVERSATION_HISTORY_DISCLOSURE_CLASS
            }
            old_payload["selection_contract"] = {
                "schema_id": history_contracts.AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
                "digest": history_contracts.CONVERSATION_HISTORY_SELECTION_DIGEST,
            }
            self.assertEqual(scope.payload, old_payload)
            self.assertEqual(
                scope.schema_id, "agent.run.conversation_context_egress_authority_scope.v4"
            )
            self.assertNotEqual(scope.digest, old.digest)
            self.assertEqual(binding.payload, before)
            for rotate_generation, rotate_resource in ((True, False), (False, True), (True, True)):
                changed = to_json_compatible(binding.payload)
                if rotate_generation:
                    changed["host_generation_id"] = changed["computer_binding"][
                        "host_generation_id"
                    ] = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
                if rotate_resource:
                    changed["computer_binding"]["resource_reference"] = (
                        "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
                    )
                rebound = SequentialAgentRunBinding(changed)
                self.assertNotEqual(rebound.digest, binding.digest)
                self.assertNotEqual(
                    sequential_function_tool_context_egress_scope(rebound).digest, old.digest
                )
                self.assertEqual(
                    sequential_function_tool_context_egress_scope_v4(rebound).payload, scope.payload
                )

    def test_v4_scope_keeps_valid_semantic_binding_changes_distinct(self):
        original = function_session_binding()
        original_scope = sequential_function_tool_context_egress_scope_v4(
            SequentialAgentRunBinding(original)
        )
        other_digest = "sha256:" + "f" * 64
        alternatives = []
        for field in (
            "agent_manifest_digest",
            "agent_runtime_artifact_revision",
            "model_manifest_digest",
            "model_runtime_artifact_revision",
        ):
            alternatives.append((field, original | {field: other_digest}))
        alternatives.append(
            ("agent_settings_revision", original | {"agent_settings_revision": "changed"})
        )
        for field in ("agent_provider_id", "agent_provider_plugin_id"):
            value = original | {field: "ai.example.changed"}
            value["runtime_requirement_digest"] = AgentRunSequentialRuntimeRequirementDescriptor(
                provider_id=value["agent_provider_id"],
                provider_plugin_id=value["agent_provider_plugin_id"],
                execution_profile=value["execution_profile"],
            ).digest
            alternatives.append((field, value))
        for group, field, binding_field in (
            ("model", "model_id", "model_id"),
            ("provider", "provider_id", "model_provider_id"),
            ("provider", "provider_plugin_id", "model_provider_plugin_id"),
        ):
            value = to_json_compatible(original)
            value[binding_field] = value["model_tools_authority_scope"][group][field] = (
                "ai.example.changed"
            )
            value["model_authority_scope_digest"] = ModelToolsAuthorityScope(
                value["model_authority_scope_schema_id"], value["model_tools_authority_scope"]
            ).digest
            alternatives.append((binding_field, value))
        for field in (
            "provider_id",
            "provider_plugin_id",
            "provider_resource_id",
            "resource_descriptor_revision",
            "resource_descriptor_digest",
            "physical_resource_lock_id",
            "principal_digest",
            "policy_digest",
            "limits_digest",
            "activated_manifest_digest",
            "runtime_artifact_revision",
        ):
            value = to_json_compatible(original)
            value["computer_binding"][field] = (
                other_digest
                if field.endswith("_digest")
                or field == "runtime_artifact_revision"
                or field == "physical_resource_lock_id"
                else "ai.example.changed"
            )
            alternatives.append(("computer_binding." + field, value))
        bound_memory = original | {
            "memory_mode": "bound",
            "memory_plugin_id": "plugin.memory.example",
            "memory_scope_id": "memory.scope.example",
            "memory_scope_digest": other_digest,
            "memory_recall_provider_id": "memory.recall.example",
            "memory_recall_binding_digest": other_digest,
            "memory_recall_authority_scope_digest": other_digest,
            "memory_observe_provider_id": "memory.observe.example",
            "memory_observe_binding_digest": other_digest,
            "memory_observe_authority_scope_digest": other_digest,
            "memory_recipient_id": "agent.memory_recipient.sequential_agent.v1",
            "memory_downstream_flow_id": "agent.memory_downstream_flow.sequential_bound_model.v1",
            "memory_policy_id": "agent.memory_policy.persistence_admitted.v1",
            "memory_limits_id": "agent.memory_limits.bounded.v1",
            "memory_recall_dependency_id": "agent.memory_dependency.recall.v1",
            "memory_observe_dependency_id": "agent.memory_dependency.observe.v1",
        }
        alternatives.append(("memory_mode", bound_memory))
        bound_scope = sequential_function_tool_context_egress_scope_v4(
            SequentialAgentRunBinding(bound_memory)
        )
        for field in (
            "memory_plugin_id",
            "memory_scope_id",
            "memory_scope_digest",
            "memory_recall_provider_id",
            "memory_recall_binding_digest",
            "memory_recall_authority_scope_digest",
            "memory_observe_provider_id",
            "memory_observe_binding_digest",
            "memory_observe_authority_scope_digest",
        ):
            changed = bound_memory | {field: DIGEST if field.endswith("_digest") else "changed"}
            with self.subTest(field=field):
                self.assertNotEqual(
                    sequential_function_tool_context_egress_scope_v4(
                        SequentialAgentRunBinding(changed)
                    ).digest,
                    bound_scope.digest,
                )
        for field, value in alternatives:
            with self.subTest(field=field):
                changed = SequentialAgentRunBinding(value)
                self.assertNotEqual(
                    sequential_function_tool_context_egress_scope_v4(changed).digest,
                    original_scope.digest,
                )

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
        for profile in (
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        ):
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
        for profile in (
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        ):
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
