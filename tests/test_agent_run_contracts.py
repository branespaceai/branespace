from __future__ import annotations

import hashlib
import json
import unittest
from collections.abc import Callable, Mapping
from typing import Any

from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_AGENT_PROVIDER_CLASS,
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
    AGENT_RUN_OUTCOME_UNKNOWN,
    AGENT_RUN_PROVIDER_RESULT_SCHEMA_ID,
    AGENT_RUN_REQUEST_SCHEMA_ID,
    AGENT_RUN_RESPONSE_SCHEMA_ID,
    AGENT_RUN_RUNTIME_REQUIREMENT_FIELDS,
    AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID,
    CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE,
    AgentRunAuthorityScope,
    AgentRunBinding,
    AgentRunContractValidationError,
    AgentRunInitiator,
    AgentRunModelRequirementDescriptor,
    AgentRunProviderResult,
    AgentRunRequest,
    AgentRunResponse,
    AgentRunTerminalWriteStage,
    agent_run_authority_scope_digest,
    agent_run_binding_digest,
    agent_run_failure_closure_payload,
    agent_run_failure_terminal_shapes,
    agent_run_failure_terminal_stage_allows_degraded_retry,
    agent_run_job_metadata_payload,
    agent_run_job_metadata_payload_for_initiator,
    agent_run_model_inference_intent_payload,
    agent_run_model_inference_relation,
    agent_run_model_inference_relation_participants,
    agent_run_move_metadata_payload,
    agent_run_runtime_requirement_digest,
    build_agent_run_bound_model_inference_request,
    classify_agent_run_handler_outcome,
    classify_agent_run_success_terminal_write_failure,
    parse_agent_run_failure_closure_payload,
    parse_agent_run_job_metadata_payload,
    parse_agent_run_model_inference_intent_payload,
    parse_agent_run_move_metadata_payload,
    select_agent_run_failure_reason,
    validate_agent_run_authority_scope_payload,
    validate_agent_run_binding_payload,
    validate_agent_run_failure_reason_code,
    validate_agent_run_initiator_payload,
    validate_agent_run_model_inference_relation,
    validate_agent_run_model_inference_relation_participants,
    validate_agent_run_narrowed_model_request_payload,
    validate_agent_run_provider_result_payload,
    validate_agent_run_request_payload,
    validate_agent_run_response_payload,
    validate_agent_run_runtime_requirement_payload,
)
from branespace.kernel.domain.branes import Relation, RelationParticipant, RelationTargetType
from branespace.kernel.domain.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.secrets import SecretValue

RUNTIME_REQUIREMENT_DIGEST = (
    "sha256:e3d0f7585205bbd27f4e6d81e4f9f7857c22679720089042b970d7a893339057"
)
MODEL_AUTHORITY_SCOPE_DIGEST = (
    "sha256:b6b298a99b1e363db14b292bc8743f73af145aeb48fd823fa7aa9cb61ff30940"
)
BINDING_DIGEST = "sha256:6590ac83deaa5a46349a15b686c1910e2ff1c87de6cdf297561bd77d580fc15b"
AGENT_AUTHORITY_SCOPE_DIGEST = (
    "sha256:55ffdfe59e73aed0d97e2d49a37ee0fb6fb8147050df6f2c04df3100b9d1db70"
)
AGENT_POLICY_TOP_LEVEL_FIELDS = (
    "max_moves",
    "move_limit",
    "token_budget",
    "cost_budget",
    "time_budget_ms",
    "timeout_ms",
    "deadline",
    "remaining_budget",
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


class AgentRunClosedSchemaRejectionTests(unittest.TestCase):
    def test_v1_closed_schemas_reject_agent_policy_top_level_fields(self) -> None:
        cases = (
            ("request", validate_agent_run_request_payload, valid_request_payload()),
            (
                "provider_result",
                validate_agent_run_provider_result_payload,
                valid_provider_result_payload(),
            ),
            ("binding", validate_agent_run_binding_payload, golden_binding_payload()),
            (
                "authority_scope",
                validate_agent_run_authority_scope_payload,
                golden_agent_authority_scope_payload(),
            ),
            (
                "job_metadata",
                parse_agent_run_job_metadata_payload,
                dict(valid_job_metadata_payload()),
            ),
            (
                "move_metadata",
                parse_agent_run_move_metadata_payload,
                dict(valid_move_metadata_payload()),
            ),
            (
                "failure_closure",
                parse_agent_run_failure_closure_payload,
                dict(valid_failure_payload()),
            ),
            ("response", validate_agent_run_response_payload, valid_response_payload()),
        )

        for contract_name, validator, payload in cases:
            for field_name in AGENT_POLICY_TOP_LEVEL_FIELDS:
                with (
                    self.subTest(contract=contract_name, field=field_name),
                    self.assertRaises(AgentRunContractValidationError),
                ):
                    validator(payload | {field_name: None})

    def test_generation_max_output_tokens_remains_transient_model_data_only(self) -> None:
        transient_model_payload = {
            "schema_version": 1,
            "input": [{"type": "text", "text": "transient prompt"}],
            "generation": {"max_output_tokens": 128},
        }

        self.assertEqual(
            validate_agent_run_narrowed_model_request_payload(transient_model_payload),
            transient_model_payload,
        )
        with self.assertRaises(AgentRunContractValidationError):
            validate_agent_run_request_payload(valid_request_payload() | {"max_output_tokens": 128})

    def test_every_closed_schema_rejects_unknown_top_level_fields(self) -> None:
        for name, validator, payload, _required_fields, _wrong_types in closed_contract_cases():
            with (
                self.subTest(contract=name),
                self.assertRaises(AgentRunContractValidationError),
            ):
                validator(payload | {"unexpected": "not accepted"})

    def test_every_closed_schema_rejects_each_missing_required_field(self) -> None:
        for name, validator, payload, required_fields, _wrong_types in closed_contract_cases():
            for field_name in required_fields:
                missing = {key: value for key, value in payload.items() if key != field_name}
                with (
                    self.subTest(contract=name, missing=field_name),
                    self.assertRaises(AgentRunContractValidationError),
                ):
                    validator(missing)

    def test_every_closed_schema_rejects_wrong_top_level_field_types(self) -> None:
        for name, validator, payload, _required_fields, wrong_types in closed_contract_cases():
            for field_name, wrong_value in wrong_types.items():
                with (
                    self.subTest(contract=name, field=field_name),
                    self.assertRaises(AgentRunContractValidationError),
                ):
                    validator(payload | {field_name: wrong_value})

    def test_text_blocks_reject_unknown_missing_wrong_type_and_empty_text(self) -> None:
        invalid_blocks = (
            {"type": "text", "text": "content", "unknown": True},
            {"type": "text"},
            {"type": "text", "text": 7},
            {"type": "text", "text": ""},
            {"type": "image", "text": "content"},
            "not-an-object",
        )
        validators = (
            (validate_agent_run_request_payload, "goal"),
            (validate_agent_run_provider_result_payload, "output"),
        )
        for validator, field_name in validators:
            base = {"schema_version": 1, field_name: [{"type": "text", "text": "valid"}]}
            for block in invalid_blocks:
                with (
                    self.subTest(validator=validator.__name__, block=block),
                    self.assertRaises(AgentRunContractValidationError),
                ):
                    validator(base | {field_name: [block]})

    def test_request_rejects_raw_secret_wrappers_and_routing_fields(self) -> None:
        with self.assertRaises(AgentRunContractValidationError):
            AgentRunRequest.from_payload(
                {"schema_version": 1, "goal": [{"type": "text", "text": SecretValue("raw")}]}
            )
        for field_name in (
            "provider_id",
            "model_id",
            "binding_digest",
            "job_id",
            "tools",
            "retries",
            "routing",
        ):
            with (
                self.subTest(field=field_name),
                self.assertRaises(AgentRunContractValidationError),
            ):
                AgentRunRequest.from_payload(valid_request_payload() | {field_name: "override"})

    def test_binding_nested_objects_reject_unknown_missing_and_wrong_types(self) -> None:
        payload = golden_binding_payload()
        for provider_field in ("agent_provider", "model_provider"):
            provider = payload[provider_field]
            assert isinstance(provider, dict)
            with self.assertRaises(AgentRunContractValidationError):
                AgentRunBinding.from_payload(
                    payload | {provider_field: provider | {"unknown": "value"}}
                )
            for field_name in provider:
                missing = {key: value for key, value in provider.items() if key != field_name}
                with (
                    self.subTest(provider=provider_field, missing=field_name),
                    self.assertRaises(AgentRunContractValidationError),
                ):
                    AgentRunBinding.from_payload(payload | {provider_field: missing})
                wrong = provider | {field_name: 7}
                with (
                    self.subTest(provider=provider_field, wrong_type=field_name),
                    self.assertRaises(AgentRunContractValidationError),
                ):
                    AgentRunBinding.from_payload(payload | {provider_field: wrong})

    def test_binding_rejects_mismatched_scope_same_plugin_and_non_terminal_model(self) -> None:
        payload = golden_binding_payload()
        with self.assertRaises(AgentRunContractValidationError):
            AgentRunBinding.from_payload(
                payload | {"model_authority_scope_digest": "sha256:" + ("a" * 64)}
            )

        model_provider = payload["model_provider"]
        assert isinstance(model_provider, dict)
        with self.assertRaises(AgentRunContractValidationError):
            AgentRunBinding.from_payload(
                payload
                | {"model_provider": model_provider | {"provider_plugin_id": "ai.example.agent"}}
            )

        composite_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id="ai.example.model.default",
            provider_plugin_id="ai.example.model",
            provider_class="composite_model",
            model_id="example-model-1",
            data_egress_class="delegated",
            connection_type_id=None,
        )
        with self.assertRaises(AgentRunContractValidationError):
            AgentRunBinding.from_payload(
                payload
                | {
                    "model_provider": model_provider
                    | {"provider_class": "composite_model", "data_egress_class": "delegated"},
                    "model_authority_scope_digest": composite_scope.digest,
                }
            )

    def test_authority_nested_agent_and_model_scopes_remain_closed(self) -> None:
        payload = golden_agent_authority_scope_payload()
        agent_provider = payload["agent_provider"]
        model_scope = payload["model_authority_scope"]
        assert isinstance(agent_provider, dict)
        assert isinstance(model_scope, dict)

        invalid = (
            payload | {"agent_provider": agent_provider | {"unknown": True}},
            payload
            | {
                "agent_provider": {
                    key: value for key, value in agent_provider.items() if key != "provider_id"
                }
            },
            payload | {"agent_provider": agent_provider | {"provider_class": "other"}},
            payload | {"model_authority_scope": model_scope | {"unknown": True}},
            payload | {"model_authority_scope": []},
        )
        for case in invalid:
            with self.assertRaises(AgentRunContractValidationError):
                AgentRunAuthorityScope.from_payload(case)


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


class AgentRunNarrowedModelRequestTests(unittest.TestCase):
    def test_validates_narrowed_request_then_injects_only_bound_model(self) -> None:
        payload = {
            "schema_version": 1,
            "input": [{"type": "text", "text": "transient prompt"}],
            "generation": {"max_output_tokens": 128},
            "metadata": {},
        }

        narrowed = validate_agent_run_narrowed_model_request_payload(payload)
        bound = build_agent_run_bound_model_inference_request(
            payload,
            selected_model_id="bound-model-1",
        )

        self.assertNotIn("model", narrowed)
        self.assertNotIn("model", payload)
        self.assertEqual(bound.payload["model"], {"requested_model_id": "bound-model-1"})
        self.assertEqual(bound.payload["input"][0]["text"], "transient prompt")

    def test_rejects_model_routing_unknown_missing_and_wrong_type_before_injection(self) -> None:
        valid = {
            "schema_version": 1,
            "input": [{"type": "text", "text": "prompt"}],
        }
        invalid = (
            valid | {"model": {"requested_model_id": "override"}},
            valid | {"provider_id": "override"},
            valid | {"routing": {}},
            {"schema_version": 1},
            valid | {"input": "prompt"},
        )
        for payload in invalid:
            with self.assertRaises(AgentRunContractValidationError):
                build_agent_run_bound_model_inference_request(
                    payload,
                    selected_model_id="bound-model-1",
                )
        with self.assertRaises(AgentRunContractValidationError):
            build_agent_run_bound_model_inference_request(valid, selected_model_id=" padded ")


class AgentRunRelationAndFailurePrecedenceTests(unittest.TestCase):
    def test_relation_builder_emits_exact_five_participant_contract(self) -> None:
        participants = valid_relation_participants()
        relation = agent_run_model_inference_relation(
            relation_id="relation-1",
            source_event_id="relation-created-event-1",
            created_at="2026-07-10T12:00:00Z",
            move_id="move-1",
            model_inference_intent_event_id="intent-event-1",
            model_invocation_started_event_id="started-event-1",
            model_invocation_terminal_event_id="terminal-event-1",
            model_inference_trace_event_id="trace-event-1",
        )

        self.assertEqual(relation.participants, participants)
        self.assertEqual(relation.relation_type, CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE)
        self.assertEqual(relation.schema_version, 1)
        self.assertIs(validate_agent_run_model_inference_relation(relation), relation)
        self.assertEqual(
            tuple(
                (participant.position, participant.role, participant.target_type.value)
                for participant in participants
            ),
            (
                (1, "move", "move"),
                (2, "model_inference_intent_event", "event"),
                (3, "model_invocation_started_event", "event"),
                (4, "model_invocation_terminal_event", "event"),
                (5, "model_inference_trace_event", "event"),
            ),
        )

    def test_relation_validator_rejects_wrong_count_role_type_position_and_reuse(self) -> None:
        participants = valid_relation_participants()
        invalid = (
            participants[:-1],
            (
                RelationParticipant(
                    role="wrong",
                    target_type=RelationTargetType.MOVE,
                    target_id="move-1",
                    position=1,
                ),
                *participants[1:],
            ),
            (
                RelationParticipant(
                    role="move",
                    target_type=RelationTargetType.EVENT,
                    target_id="move-1",
                    position=1,
                ),
                *participants[1:],
            ),
            (
                participants[0],
                RelationParticipant(
                    role="model_inference_intent_event",
                    target_type=RelationTargetType.EVENT,
                    target_id="intent-event-1",
                    position=3,
                ),
                *participants[2:],
            ),
            (
                *participants[:-1],
                RelationParticipant(
                    role="model_inference_trace_event",
                    target_type=RelationTargetType.EVENT,
                    target_id="terminal-event-1",
                    position=5,
                ),
            ),
        )
        for case in invalid:
            with self.assertRaises(AgentRunContractValidationError):
                validate_agent_run_model_inference_relation_participants(case)

        wrong_type_relation = Relation(
            id="relation-1",
            relation_type="other.relation",
            participants=participants,
            source_event_id="source-event",
            created_at="2026-07-10T12:00:00Z",
        )
        wrong_schema_relation = Relation(
            id="relation-2",
            relation_type=CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE,
            participants=participants,
            source_event_id="source-event",
            created_at="2026-07-10T12:00:00Z",
            schema_version=2,
        )
        for relation in (wrong_type_relation, wrong_schema_relation):
            with self.assertRaises(AgentRunContractValidationError):
                validate_agent_run_model_inference_relation(relation)

    def test_failure_precedence_is_exact_and_deterministic(self) -> None:
        expected = (
            "bound_model_cardinality_violated",
            "bound_model_not_attempted",
            "bound_model_authority_denied",
            "bound_model_request_invalid",
            "bound_model_unavailable",
            "bound_model_provenance_invalid",
            "bound_model_response_invalid",
            "bound_model_failed",
            "agent_authority_denied",
            "agent_provider_failed",
            "agent_provider_result_invalid",
            "agent_terminal_provenance_failed",
            "agent_terminalization_failed",
        )
        self.assertEqual(AGENT_RUN_FAILURE_REASON_PRECEDENCE, expected)
        self.assertEqual(select_agent_run_failure_reason(expected), expected[0])
        for reason in expected:
            self.assertEqual(select_agent_run_failure_reason({reason: True}), reason)
        self.assertEqual(
            select_agent_run_failure_reason(
                {"agent_provider_failed": True, "bound_model_not_attempted": True}
            ),
            "bound_model_not_attempted",
        )

    def test_failure_precedence_rejects_empty_unknown_and_wrong_type_predicates(self) -> None:
        invalid = (
            {},
            set(),
            {"unknown": True},
            {"agent_provider_failed": 1},
            "agent_provider_failed",
            (7,),
        )
        for predicates in invalid:
            with self.assertRaises(AgentRunContractValidationError):
                select_agent_run_failure_reason(predicates)  # type: ignore[arg-type]

    def test_handler_outcome_classification_is_closed_and_fail_closed(self) -> None:
        cases = (
            (
                {
                    "cardinality_violated": True,
                    "attempt_state": AGENT_RUN_OUTCOME_UNKNOWN,
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                (AGENT_RUN_OUTCOME_UNKNOWN, None),
            ),
            (
                {
                    "cardinality_violated": True,
                    "attempt_state": "succeeded",
                    "provider_failed": False,
                    "provider_result_valid": True,
                },
                ("failed", "bound_model_cardinality_violated"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": None,
                    "provider_failed": False,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_not_attempted"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": None,
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "agent_provider_failed"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "authority_denied",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_authority_denied"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "request_invalid",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_request_invalid"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "unavailable",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_unavailable"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "provenance_invalid",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_provenance_invalid"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "response_invalid",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_response_invalid"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "failed",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "bound_model_failed"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "succeeded",
                    "provider_failed": True,
                    "provider_result_valid": False,
                },
                ("failed", "agent_provider_failed"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "succeeded",
                    "provider_failed": False,
                    "provider_result_valid": False,
                },
                ("failed", "agent_provider_result_invalid"),
            ),
            (
                {
                    "cardinality_violated": False,
                    "attempt_state": "succeeded",
                    "provider_failed": False,
                    "provider_result_valid": True,
                },
                ("succeeded", None),
            ),
        )
        for inputs, expected in cases:
            with self.subTest(inputs=inputs):
                outcome = classify_agent_run_handler_outcome(**inputs)
                self.assertEqual((outcome.state, outcome.failure_reason), expected)

        for field_name in ("cardinality_violated", "provider_failed", "provider_result_valid"):
            invalid = {
                "cardinality_violated": False,
                "attempt_state": "succeeded",
                "provider_failed": False,
                "provider_result_valid": True,
                field_name: 1,
            }
            with self.subTest(field=field_name), self.assertRaises(AgentRunContractValidationError):
                classify_agent_run_handler_outcome(**invalid)
        for attempt_state in ("unknown-private-state", 7):
            with (
                self.subTest(attempt_state=attempt_state),
                self.assertRaises(AgentRunContractValidationError),
            ):
                classify_agent_run_handler_outcome(
                    cardinality_violated=False,
                    attempt_state=attempt_state,
                    provider_failed=False,
                    provider_result_valid=True,
                )

    def test_failure_terminal_shape_order_is_domain_owned_and_exact(self) -> None:
        self.assertEqual(
            tuple(
                (shape.include_relation, shape.include_trace)
                for shape in agent_run_failure_terminal_shapes(relation_eligible=True)
            ),
            ((True, True), (False, True), (False, False)),
        )
        self.assertEqual(
            tuple(
                (shape.include_relation, shape.include_trace)
                for shape in agent_run_failure_terminal_shapes(relation_eligible=False)
            ),
            ((False, True), (False, False)),
        )
        with self.assertRaises(AgentRunContractValidationError):
            agent_run_failure_terminal_shapes(relation_eligible=1)  # type: ignore[arg-type]
        self.assertEqual(
            classify_agent_run_success_terminal_write_failure(
                AgentRunTerminalWriteStage.PROVENANCE
            ),
            "agent_terminal_provenance_failed",
        )
        self.assertEqual(
            classify_agent_run_success_terminal_write_failure(
                AgentRunTerminalWriteStage.TERMINALIZATION
            ),
            "agent_terminalization_failed",
        )
        self.assertTrue(
            agent_run_failure_terminal_stage_allows_degraded_retry(
                AgentRunTerminalWriteStage.RELATION
            )
        )
        self.assertTrue(
            agent_run_failure_terminal_stage_allows_degraded_retry(AgentRunTerminalWriteStage.TRACE)
        )
        self.assertFalse(
            agent_run_failure_terminal_stage_allows_degraded_retry(
                AgentRunTerminalWriteStage.CLOSURE
            )
        )
        with self.assertRaises(AgentRunContractValidationError):
            classify_agent_run_success_terminal_write_failure(AgentRunTerminalWriteStage.TRACE)
        with self.assertRaises(AgentRunContractValidationError):
            agent_run_failure_terminal_stage_allows_degraded_retry("trace")  # type: ignore[arg-type]


def closed_contract_cases() -> tuple[
    tuple[
        str,
        Callable[[Any], object],
        dict[str, Any],
        frozenset[str],
        dict[str, Any],
    ],
    ...,
]:
    request = valid_request_payload()
    provider_result = valid_provider_result_payload()
    response = valid_response_payload()
    requirement = golden_runtime_requirement_payload()
    binding = golden_binding_payload()
    authority = golden_agent_authority_scope_payload()
    job = dict(valid_job_metadata_payload())
    move = dict(valid_move_metadata_payload())
    intent = dict(valid_intent_payload())
    failure = dict(valid_failure_payload())
    narrowed = {
        "schema_version": 1,
        "input": [{"type": "text", "text": "prompt"}],
        "metadata": {},
    }
    return (
        (
            "request",
            AgentRunRequest.from_payload,
            request,
            frozenset(("schema_version", "goal")),
            {"schema_version": True, "goal": {}, "metadata": []},
        ),
        (
            "provider_result",
            AgentRunProviderResult.from_payload,
            provider_result,
            frozenset(provider_result),
            {"schema_version": True, "output": {}},
        ),
        (
            "response",
            validate_agent_run_response_payload,
            response,
            frozenset(response),
            {
                "schema_version": True,
                "job_id": 7,
                "run_id": 7,
                "move_id": 7,
                "output": {},
            },
        ),
        (
            "runtime_requirement",
            validate_agent_run_runtime_requirement_payload,
            requirement,
            frozenset(requirement),
            {key: wrong_json_type(value) for key, value in requirement.items()},
        ),
        (
            "binding",
            validate_agent_run_binding_payload,
            binding,
            frozenset(binding),
            {key: wrong_json_type(value) for key, value in binding.items()},
        ),
        (
            "authority_scope",
            validate_agent_run_authority_scope_payload,
            authority,
            frozenset(authority),
            {key: wrong_json_type(value) for key, value in authority.items()},
        ),
        (
            "job_metadata",
            parse_agent_run_job_metadata_payload,
            job,
            frozenset(job),
            {key: wrong_json_type(value) for key, value in job.items()},
        ),
        (
            "move_metadata",
            parse_agent_run_move_metadata_payload,
            move,
            frozenset(move),
            {key: wrong_json_type(value) for key, value in move.items()},
        ),
        (
            "model_intent",
            parse_agent_run_model_inference_intent_payload,
            intent,
            frozenset(intent),
            {key: wrong_json_type(value) for key, value in intent.items()},
        ),
        (
            "failure_closure",
            parse_agent_run_failure_closure_payload,
            failure,
            frozenset(failure),
            {key: wrong_json_type(value) for key, value in failure.items()},
        ),
        (
            "narrowed_model_request",
            validate_agent_run_narrowed_model_request_payload,
            narrowed,
            frozenset(("schema_version", "input")),
            {"schema_version": True, "input": {}, "metadata": []},
        ),
    )


def valid_request_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "goal": [
            {"type": "text", "text": "achieve the goal"},
            {"type": "text", "text": "respect the boundary"},
        ],
        "metadata": {},
    }


def valid_provider_result_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "output": [
            {"type": "text", "text": "bounded output"},
            {"type": "text", "text": "second block"},
        ],
    }


def valid_response_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "job_id": "job-1",
        "run_id": "run-1",
        "move_id": "move-1",
        "output": [{"type": "text", "text": "bounded output"}],
    }


def golden_runtime_requirement_payload() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.runtime_requirement.v1",
        "schema_version": 1,
        "provider_id": "ai.example.agent.default",
        "provider_plugin_id": "ai.example.agent",
        "execution_profile": "agent.run.single_move.model_only.v1",
        "required_model_role": "agent.run.model_provider",
        "required_capability": "model.infer",
        "accepted_bound_model_callback_attempts": 1,
    }


def golden_model_authority_scope_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "provider": {
            "provider_id": "ai.example.model.default",
            "provider_plugin_id": "ai.example.model",
            "provider_class": "cloud_api",
        },
        "model": {"model_id": "example-model-1"},
        "data_egress": {"class": "external_provider"},
        "connection": {"connection_type_id": None},
    }


def golden_binding_payload() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.binding.v1",
        "schema_version": 1,
        "execution_profile": "agent.run.single_move.model_only.v1",
        "agent_provider": {
            "role": "agent.run.agent_provider",
            "provider_id": "ai.example.agent.default",
            "provider_plugin_id": "ai.example.agent",
            "capability_name": "agent.run",
            "risk_class": "high",
            "activated_manifest_digest": "sha256:" + ("1" * 64),
        },
        "model_provider": {
            "role": "agent.run.model_provider",
            "provider_id": "ai.example.model.default",
            "provider_plugin_id": "ai.example.model",
            "capability_name": "model.infer",
            "risk_class": "high",
            "activated_manifest_digest": "sha256:" + ("2" * 64),
            "provider_class": "cloud_api",
            "data_egress_class": "external_provider",
            "connection_type_id": None,
        },
        "selected_model_id": "example-model-1",
        "model_authority_scope_digest": MODEL_AUTHORITY_SCOPE_DIGEST,
        "runtime_requirement_digest": RUNTIME_REQUIREMENT_DIGEST,
    }


def golden_agent_authority_scope_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "agent_provider": {
            "provider_id": "ai.example.agent.default",
            "provider_plugin_id": "ai.example.agent",
            "provider_class": AGENT_RUN_AGENT_PROVIDER_CLASS,
            "direct_egress_class": "none",
        },
        "execution_profile": "agent.run.single_move.model_only.v1",
        "model_authority_scope": golden_model_authority_scope_payload(),
        "binding_digest": BINDING_DIGEST,
    }


def valid_job_metadata_payload() -> Mapping[str, Any]:
    return agent_run_job_metadata_payload(
        agent_run_invocation_id="agent-invocation-1",
        caller_plugin_id="caller.plugin",
        agent_provider_id="agent.default",
        agent_provider_plugin_id="agent.plugin",
        binding_digest=BINDING_DIGEST,
        agent_authority_scope_digest=AGENT_AUTHORITY_SCOPE_DIGEST,
    )


def valid_move_metadata_payload() -> Mapping[str, Any]:
    return agent_run_move_metadata_payload(
        agent_run_invocation_id="agent-invocation-1",
        agent_provider_id="agent.default",
        agent_provider_plugin_id="agent.plugin",
        model_provider_id="model.default",
        model_provider_plugin_id="model.plugin",
        selected_model_id="model-1",
        binding_digest=BINDING_DIGEST,
        model_authority_scope_digest=MODEL_AUTHORITY_SCOPE_DIGEST,
    )


def valid_intent_payload() -> Mapping[str, Any]:
    return agent_run_model_inference_intent_payload(
        agent_run_invocation_id="agent-invocation-1",
        child_model_invocation_id="model-invocation-1",
        job_id="job-1",
        run_id="run-1",
        move_id="move-1",
        caller_plugin_id="caller.plugin",
        agent_provider_id="agent.default",
        agent_provider_plugin_id="agent.plugin",
        model_provider_id="model.default",
        model_provider_plugin_id="model.plugin",
        selected_model_id="model-1",
        binding_digest=BINDING_DIGEST,
        agent_authority_scope_digest=AGENT_AUTHORITY_SCOPE_DIGEST,
        model_authority_scope_digest=MODEL_AUTHORITY_SCOPE_DIGEST,
    )


def valid_failure_payload(**overrides: Any) -> Mapping[str, Any]:
    values = {
        "agent_run_invocation_id": "agent-invocation-1",
        "job_id": "job-1",
        "run_id": "run-1",
        "move_id": "move-1",
        "caller_plugin_id": "caller.plugin",
        "agent_provider_id": "agent.default",
        "agent_provider_plugin_id": "agent.plugin",
        "model_provider_id": "model.default",
        "model_provider_plugin_id": "model.plugin",
        "selected_model_id": "model-1",
        "binding_digest": BINDING_DIGEST,
        "agent_authority_scope_digest": AGENT_AUTHORITY_SCOPE_DIGEST,
        "model_authority_scope_digest": MODEL_AUTHORITY_SCOPE_DIGEST,
        "failure_reason_code": "bound_model_failed",
        "model_intent_recorded": True,
        "model_relation_recorded": True,
        "outer_trace_recorded": True,
    }
    values.update(overrides)
    return agent_run_failure_closure_payload(**values)


def valid_relation_participants() -> tuple[RelationParticipant, ...]:
    return agent_run_model_inference_relation_participants(
        move_id="move-1",
        model_inference_intent_event_id="intent-event-1",
        model_invocation_started_event_id="started-event-1",
        model_invocation_terminal_event_id="terminal-event-1",
        model_inference_trace_event_id="trace-event-1",
    )


def wrong_json_type(value: Any) -> Any:
    if type(value) is bool:
        return 0
    if type(value) is int:
        return True
    if isinstance(value, str):
        return 7
    if isinstance(value, list):
        return {}
    if isinstance(value, dict):
        return []
    if value is None:
        return 7
    raise AssertionError(f"no wrong type fixture for {type(value)!r}")


def independent_digest(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        payload,
        allow_nan=False,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    return f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


if __name__ == "__main__":
    unittest.main()
