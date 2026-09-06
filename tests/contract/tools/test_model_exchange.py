from __future__ import annotations

import base64
import hashlib
import unittest

from branespace.kernel.domain.models.model_inference import ModelInferenceRequest
from branespace.plugin_api.contracts.agent_tools_v1 import (
    AgentToolArgumentsSchema,
    AgentToolContractValidationError,
    AgentToolDefinition,
    tool_definition_set_digest,
)
from branespace.plugin_api.contracts.model_infer_tools_v1 import (
    ContextualModelInferenceToolsRequest,
    ModelAssistantOutput,
    ModelInferenceToolsRequest,
    ModelInferenceToolsResponse,
    ModelMalformedProposal,
    ModelToolObservationFrame,
    ModelToolProposal,
    ModelToolResultFrame,
    validate_tool_exchange,
)

CALL = "00000000-0000-4000-8000-000000000001"
NEXT = "00000000-0000-4000-8000-000000000002"


def definitions():
    schema = AgentToolArgumentsSchema(
        {
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
            "additionalProperties": False,
        }
    )
    tool = AgentToolDefinition.create(
        tool_alias="tool_0001", public_name="Echo", public_description="", arguments_schema=schema
    )
    return [tool.payload]


def request(exchange=None):
    tools = definitions()
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": "Echo hello"}],
        "tool_definitions": tools,
        "tool_definition_set_digest": tool_definition_set_digest("sha256:" + "1" * 64, tools),
        "tool_exchange": [] if exchange is None else exchange,
    }


def proposal(call=CALL):
    return {
        "schema_version": 1,
        "kind": "proposal",
        "model_call_id": call,
        "tool_alias": "tool_0001",
        "arguments_canonical_json": '{"message":"hello"}',
    }


def success(call=CALL):
    return {
        "schema_version": 1,
        "kind": "success",
        "model_call_id": call,
        "tool_alias": "tool_0001",
        "settlement": "succeeded",
        "content_class": "text",
        "text_content": "hello",
    }


def failure(call=CALL):
    return {
        "schema_version": 1,
        "kind": "failure",
        "model_call_id": call,
        "tool_alias": "tool_0001",
        "settlement": "failed",
        "failure_kind": "unavailable",
        "effect_certainty": "no_effect",
        "stage": "admission",
        "recovery": "disable_tool",
        "diagnostic_code": "provider_unavailable",
    }


class ToolAwareModelContractTests(unittest.TestCase):
    def test_model_contract_accepts_exactly_one_closed_output_variant(self):
        cases = [
            (
                {"response_kind": "assistant", "assistant_text": "done", "stop_reason": "complete"},
                ModelAssistantOutput,
            ),
            (
                {
                    "response_kind": "tool_proposal",
                    "proposal": {"tool_alias": "tool_0001", "arguments_json": "{}"},
                },
                ModelToolProposal,
            ),
            (
                {
                    "response_kind": "malformed_proposal",
                    "malformed_reason": "proposal_batch_unsupported",
                },
                ModelMalformedProposal,
            ),
        ]
        for payload, variant in cases:
            response = ModelInferenceToolsResponse({"schema_version": 1} | payload)
            self.assertIsInstance(response.result, variant)

    def test_mixed_batched_empty_and_wrong_branch_fields_never_form_a_proposal(self):
        cases = [
            {"response_kind": "assistant", "assistant_text": "", "stop_reason": "complete"},
            {
                "response_kind": "tool_proposal",
                "proposal": {"tool_alias": "tool_0001", "arguments_json": "{}"},
                "assistant_text": "and text",
            },
            {
                "response_kind": "tool_proposal",
                "proposal": [{"tool_alias": "tool_0001", "arguments_json": "{}"}],
            },
            {
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": "tool_0001",
                    "arguments_json": "{}",
                    "provider_call_id": "native",
                },
            },
            {
                "response_kind": "assistant",
                "assistant_text": "ok",
                "stop_reason": "complete",
                "malformed_reason": None,
            },
            {"response_kind": "malformed_proposal", "malformed_reason": "raw provider exception"},
            {"response_kind": "tool_proposal"},
        ]
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(AgentToolContractValidationError):
                ModelInferenceToolsResponse({"schema_version": 1} | payload)
        with self.assertRaises(AgentToolContractValidationError):
            ModelInferenceToolsResponse(
                {
                    "schema_version": True,
                    "response_kind": "assistant",
                    "assistant_text": "ok",
                    "stop_reason": "complete",
                }
            )

    def test_unvalidated_arguments_and_unknown_alias_remain_suggestions_only(self):
        response = ModelInferenceToolsResponse(
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": "untrusted-unknown-name",
                    "arguments_json": "{malformed",
                },
            }
        )
        self.assertIsInstance(response.result, ModelToolProposal)
        with self.assertRaises(AgentToolContractValidationError):
            validate_tool_exchange(
                [proposal() | {"arguments_canonical_json": "{malformed"}, success()], definitions()
            )

    def test_tools_request_uses_ordinary_fields_and_old_contract_stays_closed(self):
        payload = request([proposal(), success()])
        parsed = ModelInferenceToolsRequest(payload)
        self.assertEqual(parsed.payload["tool_exchange"][1]["text_content"], "hello")
        with self.assertRaises(ValueError):
            ModelInferenceRequest(payload)
        payload["tool_exchange"][1]["text_content"] = "changed"
        self.assertEqual(parsed.payload["tool_exchange"][1]["text_content"], "hello")
        with self.assertRaises(TypeError):
            parsed.payload["tool_definitions"][0]["tool_alias"] = "other"

    def test_tools_request_rejects_missing_fields_extra_metadata_and_bad_limits(self):
        cases = []
        for field in ("tool_definitions", "tool_definition_set_digest", "tool_exchange"):
            changed = request()
            del changed[field]
            cases.append(changed)
        cases.extend(
            [
                request() | {"tools": []},
                request() | {"schema_version": True},
                request() | {"generation": {"max_output_tokens": True}},
                request() | {"generation": {"max_output_tokens": 262145}},
                request() | {"input": [{"type": "text", "text": "x"}] * 17},
                request() | {"metadata": {"registry": "hidden"}},
                request() | {"tool_definition_set_digest": "not-a-digest"},
            ]
        )
        for case in cases:
            with self.subTest(case=case), self.assertRaises(AgentToolContractValidationError):
                ModelInferenceToolsRequest(case)

    def test_contextual_request_keeps_existing_exact_artifact_custody_checks(self):
        payload = request()
        content = b"hello"
        artifact = {
            "type": "artifact",
            "artifact_id": CALL,
            "artifact_version_id": NEXT,
            "content_object_id": hashlib.sha256(content).hexdigest(),
            "display_name": "hello.txt",
            "media_type": "text/plain",
            "size_bytes": len(content),
            "encoding": "base64",
            "data": base64.b64encode(content).decode(),
        }
        payload["input"].append(artifact)
        parsed = ContextualModelInferenceToolsRequest(payload)
        self.assertEqual(parsed.payload["input"][1]["size_bytes"], 5)
        with self.assertRaises(AgentToolContractValidationError):
            ModelInferenceToolsRequest(payload)
        artifact["content_object_id"] = "0" * 64
        with self.assertRaises(AgentToolContractValidationError):
            ContextualModelInferenceToolsRequest(payload)


class ToolExchangeTests(unittest.TestCase):
    def test_serial_success_and_known_no_effect_failure_are_valid_transcripts(self):
        for value in (
            [proposal(), success()],
            [proposal(), failure(), proposal(NEXT), success(NEXT)],
        ):
            self.assertEqual(len(validate_tool_exchange(value, definitions())), len(value))

    def test_missing_reordered_duplicated_or_forged_correlations_reject(self):
        cases = [
            [proposal()],
            [success()],
            [success(), proposal()],
            [proposal(), success(NEXT)],
            [proposal(), proposal(NEXT), success()],
            [proposal(), success(), proposal(), success()],
            [proposal(), success() | {"tool_alias": "tool_0002"}],
            [proposal() | {"model_call_id": "native-call-id"}, success()],
        ]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(AgentToolContractValidationError):
                validate_tool_exchange(value, definitions())

    def test_result_content_branches_omit_every_irrelevant_field(self):
        good = success() | {
            "content_class": "canonical_json",
            "canonical_json_content": '{"answer":42}',
        }
        del good["text_content"]
        validate_tool_exchange([proposal(), good], definitions())
        for changed in (
            good | {"text_content": None},
            good | {"canonical_json_content": '{ "answer":42}'},
            success() | {"content_class": "text_and_canonical_json"},
            success() | {"provider_body": "raw"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                validate_tool_exchange([proposal(), changed], definitions())
        result = {key: value for key, value in good.items() if key != "kind"}
        ModelToolResultFrame(result)
        with self.assertRaises(AgentToolContractValidationError):
            ModelToolResultFrame(result | {"tool_alias": "unknown"})

    def test_failure_cannot_contain_raw_arguments_result_unknown_or_free_text(self):
        for changed in (
            failure() | {"arguments_json": "private"},
            failure() | {"result_text": "private"},
            failure() | {"effect_certainty": "outcome_unknown"},
            failure() | {"diagnostic_code": "remote error text"},
            failure() | {"failure_kind": "exception"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                validate_tool_exchange([proposal(), changed], definitions())
            with self.assertRaises(AgentToolContractValidationError):
                ModelToolObservationFrame(
                    {key: value for key, value in changed.items() if key != "kind"}
                )

    def test_confirmed_effect_failure_stops_further_exchange_and_forbids_repair(self):
        stopped = failure() | {
            "failure_kind": "failed",
            "stage": "response",
            "effect_certainty": "confirmed_effect",
            "recovery": "stop",
        }
        validate_tool_exchange([proposal(), stopped], definitions())
        for value in (
            [proposal(), stopped | {"recovery": "repair"}],
            [proposal(), stopped, proposal(NEXT), success(NEXT)],
        ):
            with self.assertRaises(AgentToolContractValidationError):
                validate_tool_exchange(value, definitions())

    def test_unknown_alias_observation_uses_only_fixed_content_free_sentinel(self):
        rejected = failure() | {
            "tool_alias": "unknown",
            "failure_kind": "rejected",
            "stage": "proposal",
            "recovery": "repair",
            "diagnostic_code": "unknown_tool_alias",
        }
        validate_tool_exchange([rejected], definitions())
        ModelToolObservationFrame({key: value for key, value in rejected.items() if key != "kind"})
        for changed in (
            rejected | {"tool_alias": "untrusted-original-name"},
            rejected | {"stage": "dispatch"},
            rejected | {"diagnostic_code": "tool_failed"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                validate_tool_exchange([changed], definitions())


if __name__ == "__main__":
    unittest.main()
