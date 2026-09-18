from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunAuthorityScope,
    AgentRunBinding,
    AgentRunRequest,
    validate_agent_run_authority_scope_payload,
    validate_agent_run_binding_payload,
    validate_agent_run_provider_result_payload,
    validate_agent_run_request_payload,
    validate_agent_run_response_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    build_agent_run_bound_model_inference_request,
    parse_agent_run_failure_closure_payload,
    parse_agent_run_job_metadata_payload,
    parse_agent_run_move_metadata_payload,
    validate_agent_run_narrowed_model_request_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AgentRunContractValidationError,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.substrate.secrets import SecretValue
from tests.support.agents.runs.contracts import (
    closed_contract_cases,
    golden_agent_authority_scope_payload,
    golden_binding_payload,
    valid_failure_payload,
    valid_job_metadata_payload,
    valid_move_metadata_payload,
    valid_provider_result_payload,
    valid_request_payload,
    valid_response_payload,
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


if __name__ == "__main__":
    unittest.main()
