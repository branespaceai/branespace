from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunAuthorityScope,
    AgentRunBinding,
    AgentRunInitiator,
    AgentRunModelRequirementDescriptor,
    AgentRunProviderResult,
    AgentRunRequest,
    AgentRunResponse,
    agent_run_authority_scope_digest,
    agent_run_binding_digest,
    agent_run_runtime_requirement_digest,
    validate_agent_run_initiator_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_job_metadata_payload_for_initiator,
    parse_agent_run_failure_closure_payload,
    parse_agent_run_job_metadata_payload,
    parse_agent_run_model_inference_intent_payload,
    parse_agent_run_move_metadata_payload,
    validate_agent_run_failure_reason_code,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_AGENT_PROVIDER_ROLE,
    AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_BINDING_SCHEMA_ID,
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_FAILURE_CLOSED_EVENT_TYPE,
    AGENT_RUN_FAILURE_CLOSURE_FIELDS,
    AGENT_RUN_FAILURE_CLOSURE_SCHEMA_ID,
    AGENT_RUN_FAILURE_REASON_PRECEDENCE,
    AGENT_RUN_INITIATOR_SCHEMA_ID,
    AGENT_RUN_JOB_METADATA_FIELDS,
    AGENT_RUN_JOB_METADATA_SCHEMA_ID,
    AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID,
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_MODEL_INFERENCE_INTENT_FIELDS,
    AGENT_RUN_MODEL_INFERENCE_INTENT_RECORDED_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_ID,
    AGENT_RUN_MODEL_PROVIDER_ROLE,
    AGENT_RUN_MOVE_METADATA_FIELDS,
    AGENT_RUN_MOVE_METADATA_SCHEMA_ID,
    AGENT_RUN_MOVE_TYPE,
    AGENT_RUN_PROVIDER_RESULT_SCHEMA_ID,
    AGENT_RUN_REQUEST_SCHEMA_ID,
    AGENT_RUN_RESPONSE_SCHEMA_ID,
    AGENT_RUN_RUNTIME_REQUIREMENT_FIELDS,
    AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID,
    CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE,
    AgentRunContractValidationError,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from tests.support.agents.runs.contracts import (
    AGENT_AUTHORITY_SCOPE_DIGEST,
    BINDING_DIGEST,
    MODEL_AUTHORITY_SCOPE_DIGEST,
    RUNTIME_REQUIREMENT_DIGEST,
    golden_agent_authority_scope_payload,
    golden_binding_payload,
    golden_model_authority_scope_payload,
    golden_runtime_requirement_payload,
    independent_digest,
    valid_failure_payload,
    valid_intent_payload,
    valid_job_metadata_payload,
    valid_move_metadata_payload,
    valid_provider_result_payload,
    valid_request_payload,
    wrong_json_type,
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

    def test_binding_golden_digest_is_exact(self) -> None:
        payload = golden_binding_payload()
        binding = AgentRunBinding.from_payload(payload)
        self.assertEqual(binding.payload, payload)
        self.assertEqual(independent_digest(payload), BINDING_DIGEST)
        self.assertEqual(binding.digest, BINDING_DIGEST)
        self.assertEqual(agent_run_binding_digest(binding), BINDING_DIGEST)

    def test_composed_authority_golden_digest_is_exact(self) -> None:
        model_payload = golden_model_authority_scope_payload()
        payload = golden_agent_authority_scope_payload()
        scope = AgentRunAuthorityScope.from_payload(payload)
        self.assertEqual(independent_digest(model_payload), MODEL_AUTHORITY_SCOPE_DIGEST)
        self.assertEqual(independent_digest(payload), AGENT_AUTHORITY_SCOPE_DIGEST)
        self.assertEqual(scope.digest, AGENT_AUTHORITY_SCOPE_DIGEST)
        self.assertEqual(
            agent_run_authority_scope_digest(scope),
            AGENT_AUTHORITY_SCOPE_DIGEST,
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

    def test_initiator_contract_distinguishes_plugin_and_direct_operator_exactly(self) -> None:
        plugin = AgentRunInitiator.for_plugin("ai.example.caller")
        cli = AgentRunInitiator.for_local_operator(command_origin="local.cli")
        http = AgentRunInitiator.for_local_operator(command_origin="local.http")
        self.assertEqual(plugin.kind, "plugin")
        self.assertEqual(plugin.actor_id, "ai.example.caller")
        self.assertEqual(plugin.caller_plugin_id, "ai.example.caller")
        self.assertEqual(plugin.authority_mode, "scoped_grant")
        for initiator in (cli, http):
            self.assertEqual(initiator.kind, "local_operator")
            self.assertEqual(initiator.actor_id, AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID)
            self.assertIsNone(initiator.caller_plugin_id)
            self.assertEqual(initiator.authority_mode, "direct_command")
            self.assertEqual(
                validate_agent_run_initiator_payload(initiator.payload),
                initiator.payload,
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

    def test_direct_job_metadata_uses_closed_v2_shape_without_reinterpreting_v1(self) -> None:
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.http")
        payload = agent_run_job_metadata_payload_for_initiator(
            agent_run_invocation_id="agent-invocation-1",
            initiator=initiator,
            agent_provider_id="agent-provider",
            agent_provider_plugin_id="agent-plugin",
            binding_digest=BINDING_DIGEST,
            agent_authority_scope_digest=AGENT_AUTHORITY_SCOPE_DIGEST,
        )
        self.assertEqual(payload["schema_id"], AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID)
        self.assertEqual(payload["schema_version"], 2)
        self.assertEqual(payload["initiator"], initiator.payload)
        self.assertNotIn("caller_plugin_id", payload)
        self.assertEqual(parse_agent_run_job_metadata_payload(payload), payload)
        mixed = dict(payload)
        mixed["schema_id"] = AGENT_RUN_JOB_METADATA_SCHEMA_ID
        mixed["schema_version"] = 1
        mixed["caller_plugin_id"] = "ai.example.caller"
        with self.assertRaises(AgentRunContractValidationError):
            parse_agent_run_job_metadata_payload(mixed)
        self.assertEqual(AGENT_RUN_INITIATOR_SCHEMA_ID, "agent.run.initiator.v1")

    def test_request_result_and_response_are_closed_frozen_text_contracts(self) -> None:
        request_payload = valid_request_payload()
        result_payload = valid_provider_result_payload()
        request = AgentRunRequest.from_payload(request_payload)
        result = AgentRunProviderResult.from_payload(result_payload)
        response = AgentRunResponse.from_result(
            job_id="job-1",
            run_id="run-1",
            move_id="move-1",
            provider_result=result,
        )
        request_payload["goal"][0]["text"] = "changed"  # type: ignore[index]
        result_payload["output"][0]["text"] = "changed"  # type: ignore[index]
        self.assertEqual(request.text_goals, ("achieve the goal", "respect the boundary"))
        self.assertEqual(result.text_outputs, ("bounded output", "second block"))
        self.assertEqual(response.text_outputs, result.text_outputs)
        self.assertEqual(response.payload["job_id"], "job-1")
        self.assertEqual(response.payload["run_id"], "run-1")
        self.assertEqual(response.payload["move_id"], "move-1")
        with self.assertRaises(TypeError):
            request.payload["schema_version"] = 2
        with self.assertRaises(TypeError):
            result.payload["output"][0]["text"] = "changed"

    def test_runtime_requirement_descriptor_derives_and_freezes_fixed_payload(self) -> None:
        descriptor = AgentRunModelRequirementDescriptor(
            provider_id="agent.default",
            provider_plugin_id="agent.plugin",
        )
        self.assertEqual(frozenset(descriptor.payload), AGENT_RUN_RUNTIME_REQUIREMENT_FIELDS)
        self.assertEqual(descriptor.payload["schema_id"], AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID)
        self.assertEqual(descriptor.payload["execution_profile"], AGENT_RUN_EXECUTION_PROFILE)
        self.assertEqual(descriptor.payload["required_model_role"], AGENT_RUN_MODEL_PROVIDER_ROLE)
        self.assertEqual(descriptor.payload["required_capability"], "model.infer")
        self.assertEqual(descriptor.payload["accepted_bound_model_callback_attempts"], 1)
        with self.assertRaises(TypeError):
            descriptor.payload["provider_id"] = "other"

    def test_binding_from_parts_and_authority_from_parts_remain_composed(self) -> None:
        model_scope = ModelInferenceAuthorityScope.from_payload(
            golden_model_authority_scope_payload()
        )
        binding = AgentRunBinding.from_parts(
            agent_provider_id="ai.example.agent.default",
            agent_provider_plugin_id="ai.example.agent",
            agent_activated_manifest_digest="sha256:" + ("1" * 64),
            model_provider_id="ai.example.model.default",
            model_provider_plugin_id="ai.example.model",
            model_activated_manifest_digest="sha256:" + ("2" * 64),
            model_provider_class="cloud_api",
            model_data_egress_class="external_provider",
            model_connection_type_id=None,
            selected_model_id="example-model-1",
            model_authority_scope_digest=model_scope.digest,
            runtime_requirement_digest=RUNTIME_REQUIREMENT_DIGEST,
        )
        authority = AgentRunAuthorityScope.from_parts(
            agent_provider_id="ai.example.agent.default",
            agent_provider_plugin_id="ai.example.agent",
            model_authority_scope=model_scope,
            binding=binding,
        )
        self.assertEqual(binding.digest, BINDING_DIGEST)
        self.assertEqual(authority.digest, AGENT_AUTHORITY_SCOPE_DIGEST)
        self.assertEqual(authority.schema_id, AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID)
        with self.assertRaises(AgentRunContractValidationError):
            AgentRunAuthorityScope.from_parts(
                agent_provider_id="other.agent",
                agent_provider_plugin_id="ai.example.agent",
                model_authority_scope=model_scope,
                binding=binding,
            )


class AgentRunDurablePayloadTests(unittest.TestCase):
    def test_builders_emit_exact_closed_metadata_and_parsers_round_trip(self) -> None:
        cases = (
            (
                valid_job_metadata_payload(),
                AGENT_RUN_JOB_METADATA_FIELDS,
                parse_agent_run_job_metadata_payload,
            ),
            (
                valid_move_metadata_payload(),
                AGENT_RUN_MOVE_METADATA_FIELDS,
                parse_agent_run_move_metadata_payload,
            ),
            (
                valid_intent_payload(),
                AGENT_RUN_MODEL_INFERENCE_INTENT_FIELDS,
                parse_agent_run_model_inference_intent_payload,
            ),
            (
                valid_failure_payload(),
                AGENT_RUN_FAILURE_CLOSURE_FIELDS,
                parse_agent_run_failure_closure_payload,
            ),
        )
        for payload, expected_fields, parser in cases:
            with self.subTest(parser=parser.__name__):
                self.assertEqual(frozenset(payload), expected_fields)
                self.assertEqual(parser(payload), payload)
                self.assertIs(payload["payload_persisted"], False)
                self.assertIs(payload["response_data_persisted"], False)
                self.assertNotIn("goal", payload)
                self.assertNotIn("input", payload)
                self.assertNotIn("output", payload)

    def test_every_durable_field_rejects_a_different_json_type(self) -> None:
        cases = (
            (parse_agent_run_job_metadata_payload, valid_job_metadata_payload()),
            (parse_agent_run_move_metadata_payload, valid_move_metadata_payload()),
            (parse_agent_run_model_inference_intent_payload, valid_intent_payload()),
            (parse_agent_run_failure_closure_payload, valid_failure_payload()),
        )
        for parser, payload in cases:
            for field_name, value in payload.items():
                with (
                    self.subTest(parser=parser.__name__, field=field_name),
                    self.assertRaises(AgentRunContractValidationError),
                ):
                    parser(dict(payload) | {field_name: wrong_json_type(value)})

    def test_durable_persistence_flags_are_exact_false(self) -> None:
        for parser, payload in (
            (parse_agent_run_job_metadata_payload, valid_job_metadata_payload()),
            (parse_agent_run_move_metadata_payload, valid_move_metadata_payload()),
            (parse_agent_run_model_inference_intent_payload, valid_intent_payload()),
            (parse_agent_run_failure_closure_payload, valid_failure_payload()),
        ):
            for field_name in ("payload_persisted", "response_data_persisted"):
                with (
                    self.subTest(parser=parser.__name__, field=field_name),
                    self.assertRaises(AgentRunContractValidationError),
                ):
                    parser(dict(payload) | {field_name: True})

    def test_failure_closure_accepts_only_fixed_reasons_and_coherent_flags(self) -> None:
        for reason in AGENT_RUN_FAILURE_REASON_PRECEDENCE:
            payload = valid_failure_payload(failure_reason_code=reason)
            self.assertEqual(payload["failure_reason_code"], reason)
            self.assertEqual(validate_agent_run_failure_reason_code(reason), reason)

        with self.assertRaises(AgentRunContractValidationError):
            valid_failure_payload(failure_reason_code="provider exploded")
        with self.assertRaises(AgentRunContractValidationError):
            valid_failure_payload(
                model_intent_recorded=False,
                model_relation_recorded=True,
                outer_trace_recorded=True,
            )
        with self.assertRaises(AgentRunContractValidationError):
            valid_failure_payload(
                model_intent_recorded=True,
                model_relation_recorded=True,
                outer_trace_recorded=False,
            )


if __name__ == "__main__":
    unittest.main()
