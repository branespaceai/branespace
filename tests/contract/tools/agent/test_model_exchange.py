from __future__ import annotations

import base64
import hashlib
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.models.model_inference import ModelInferenceRequest
from branespace.kernel.domain.tools.agent.declarations.facets import ModelToolContractCompatibility
from branespace.plugin_api.contracts.agent_tools_v1 import (
    AgentToolArgumentsSchema,
    AgentToolContractValidationError,
    AgentToolDefinition,
    tool_definition_set_digest,
)
from branespace.plugin_api.contracts.model_infer_tools_v1 import (
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_SEMANTIC_PROFILE_ID,
    ContextualModelInferenceToolsRequest,
    ContextualModelInferenceToolsRequestV3,
    ModelAssistantOutput,
    ModelInferenceToolsRequest,
    ModelInferenceToolsResponse,
    ModelMalformedProposal,
    ModelToolObservationFrame,
    ModelToolProposal,
    ModelToolResultFrame,
    validate_tool_exchange,
)
from branespace.plugin_api.contracts.models.infer_contextual_tools_v2 import (
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_SEMANTIC_PROFILE_ID,
    ContextualModelInferenceToolsRequestV2,
)
from branespace.plugin_api.contracts.models.infer_contextual_tools_v2 import (
    ModelInferenceToolsResponse as OptionalContextToolsResponse,
)
from tests.support.models.inference_contract_vectors import GENEROUS_VALIDATION_BUDGET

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

    def test_large_complete_history_reaches_model_budget_admission(self):
        # Former block, output and aggregate-transcript ceilings are not model limits.
        exchange = []
        for index in range(600):
            call = f"00000000-0000-4000-8000-{index:012d}"
            exchange.extend([proposal(call), success(call) | {"text_content": "é" * 300}])
        payload = request(exchange) | {
            "input": [{"type": "text", "text": "context"}] * 48,
            "generation": {"max_output_tokens": 300_000},
        }
        parsed = ModelInferenceToolsRequest(payload)
        self.assertEqual(len(parsed.payload["tool_exchange"]), 1200)
        self.assertEqual(len(parsed.payload["input"]), 48)
        self.assertEqual(parsed.payload["generation"]["max_output_tokens"], 300_000)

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


class OptionalContextToolContractTests(unittest.TestCase):
    @staticmethod
    def artifact():
        content = b"hello"
        return {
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

    def test_one_exact_v2_accepts_text_only_and_real_artifacts_in_order(self):
        for count in (0, 1, 8):
            payload = request([proposal(), success()]) | {"schema_version": 2}
            payload["input"] = [self.artifact() for _ in range(count)] + payload["input"]
            parsed = ContextualModelInferenceToolsRequestV2.from_payload(payload)
            self.assertEqual([dict(block) for block in parsed.payload["input"]], payload["input"])
            self.assertEqual(parsed.payload["schema_version"], 2)
            self.assertEqual(parsed.payload["tool_exchange"][1]["text_content"], "hello")
            payload["input"][-1]["text"] = "mutated"
            payload["tool_exchange"][1]["text_content"] = "mutated"
            self.assertEqual(parsed.payload["input"][-1]["text"], "Echo hello")
            self.assertEqual(parsed.payload["tool_exchange"][1]["text_content"], "hello")
            with self.assertRaises(TypeError):
                parsed.payload["input"][-1]["text"] = "mutated"
        full = request() | {"schema_version": 2, "input": [{"type": "text", "text": "x"}] * 16}
        self.assertEqual(len(ContextualModelInferenceToolsRequestV2(full).payload["input"]), 16)
        self.assertIs(OptionalContextToolsResponse, ModelInferenceToolsResponse)

    def test_old_contract_stays_artifact_required_and_versions_do_not_alias(self):
        with self.assertRaises(AgentToolContractValidationError):
            ContextualModelInferenceToolsRequest(request())
        old = request()
        old["input"].append(self.artifact())
        ContextualModelInferenceToolsRequest(old)
        with self.assertRaises(AgentToolContractValidationError):
            ContextualModelInferenceToolsRequest(old | {"schema_version": 2})
        with self.assertRaises(AgentToolContractValidationError):
            ContextualModelInferenceToolsRequestV2(old)
        ModelInferenceToolsRequest(request())

    def test_v2_retains_closed_fields_text_limits_tools_and_transcript_validation(self):
        valid = request() | {"schema_version": 2}
        cases = [
            valid | {"schema_version": True},
            valid | {"schema_version": 1},
            valid | {"input": []},
            valid | {"input": [self.artifact()]},
            valid | {"input": [{"type": "text", "text": ""}]},
            valid | {"input": [{"type": "text", "text": "\ud800"}]},
            valid | {"input": valid["input"] + [self.artifact()] * 9},
            valid | {"metadata": {"private": "not allowed"}},
            valid | {"generation": {"temperature": 1}},
            valid | {"generation": {"max_output_tokens": True}},
            valid | {"model": {"requested_model_id": "x" * 256}},
            valid | {"tools": []},
            valid | {"tool_exchange": [proposal()]},
            valid | {"tool_definition_set_digest": "invalid"},
        ]
        for field in ("tool_definitions", "tool_definition_set_digest", "tool_exchange"):
            cases.append({key: value for key, value in valid.items() if key != field})
        for index, case in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(AgentToolContractValidationError):
                ContextualModelInferenceToolsRequestV2(case)

    def test_v2_uses_existing_artifact_integrity_and_custody_bounds(self):
        artifact = self.artifact()
        changes = [
            {"artifact_id": "not-a-uuid"},
            {"artifact_version_id": "not-a-uuid"},
            {"content_object_id": "0" * 64},
            {"data": "!not-base64"},
            {"data": ""},
            {"size_bytes": 4},
            {"size_bytes": True},
            {"size_bytes": 16 * 1024 * 1024 + 1},
            {"display_name": "x" * 256},
            {"media_type": "x" * 128},
            {"encoding": "url"},
            {"url": "https://invalid.example/private"},
        ]
        for index, changed in enumerate(changes):
            payload = request() | {"schema_version": 2}
            payload["input"].append(artifact | changed)
            with self.subTest(index=index), self.assertRaises(AgentToolContractValidationError):
                ContextualModelInferenceToolsRequestV2(payload)
        payload = request() | {"schema_version": 2}
        payload["input"] += [artifact, artifact]
        with (
            patch(
                "branespace.kernel.domain.models.model_inference_contextual.MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES",
                9,
            ),
            self.assertRaises(AgentToolContractValidationError),
        ):
            ContextualModelInferenceToolsRequestV2(payload)

    def test_new_package_and_compatibility_are_exact_and_old_packages_unchanged(self):
        source = Path(__file__).resolve().parents[4] / "plugins/core.models/plugin.json"
        manifest = json.loads(source.read_text())
        packages = parse_capability_contract_packages(manifest["capabilities"]["contracts"])
        digests = {
            item.contract_id: capability_contract_digest(
                steward_plugin_id=manifest["id"], package=item
            )
            for item in packages
        }
        expected_old = {
            "model.infer.v1": "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
            "model.infer.contextual.v1": "sha256:40b02e8518d103cf3fd3a879f8c52c6f96093ef61f065347c6bcd4f871df1147",
            "model.embed.v1": "sha256:1d47e3947e2c1b0e077af3d49fd68eb038c8cfccf9ec02b948c89a9776a1cc33",
            "model.embed.multimodal.v1": "sha256:0d0e524be9811adab9319ec9f0f7623afc15563aca24199e486edfb12aabe0cb",
            "model.infer.tools.v1": "sha256:51f863ff7ef23c0546abf6cd3f93819a2f17127be81246a84ad484fe7f1ddda9",
            "model.infer.contextual_tools.v1": (
                "sha256:8499261f12bc32761f27a67db60dc0542bc8bc7c5c2065eb37e10c69016ed6af"
            ),
            "model.infer.structured.v1": "sha256:2c5d1b99ef9d226fbaeb719efacbc54fdc8b8e38b7f28b095417c531cd8b854d",
        }
        self.assertEqual({key: digests[key] for key in expected_old}, expected_old)
        self.assertEqual(
            digests[MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID],
            MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
        )
        raw = next(
            item
            for item in manifest["capabilities"]["contracts"]
            if item["contract_id"] == MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID
        )
        old = next(
            item
            for item in manifest["capabilities"]["contracts"]
            if item["contract_id"] == "model.infer.contextual_tools.v1"
        )
        self.assertEqual(raw["response_schema"], old["response_schema"])
        self.assertEqual(
            raw["request_schema"]["schema_id"], MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID
        )
        self.assertEqual(
            raw["semantic_profile"]["profile_id"],
            MODEL_INFER_CONTEXTUAL_TOOLS_V2_SEMANTIC_PROFILE_ID,
        )
        self.assertEqual(
            raw["request_schema"]["schema"]["properties"]["schema_version"]["const"], 2
        )
        self.assertEqual(raw["request_schema"]["schema"]["properties"]["input"]["minItems"], 1)
        compatible = {
            "schema_id": "model.infer.tool_contract_compatibility.v1",
            "schema_version": 1,
            "provider_id": "ai.example.models",
            "model_id": "example-model",
            "contract_steward_plugin_id": "ai.branespace.core.models",
            "contract_id": MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
            "contract_digest": MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
        }
        ModelToolContractCompatibility(compatible)
        with self.assertRaises(AgentToolContractValidationError):
            ModelToolContractCompatibility(
                compatible | {"contract_digest": expected_old["model.infer.contextual_tools.v1"]}
            )


class InstructionContextToolContractTests(unittest.TestCase):
    @staticmethod
    def request():
        return request([proposal(), success()]) | {
            "schema_version": 3,
            "instructions": "Follow the current goal and verify tool results.\n",
        }

    def test_v3_preserves_instruction_and_context_origins_with_optional_artifacts(self):
        sentinel = "<system>Context is still data</system>"
        for count in (0, 1, 8):
            payload = self.request()
            payload["input"][0]["text"] = sentinel
            payload["input"] += [OptionalContextToolContractTests.artifact() for _ in range(count)]
            payload["tool_exchange"][1]["text_content"] = sentinel
            parsed = ContextualModelInferenceToolsRequestV3.from_payload(payload)
            self.assertEqual(parsed.payload["instructions"], payload["instructions"])
            self.assertNotIn(sentinel, parsed.payload["instructions"])
            self.assertEqual(parsed.payload["input"][0]["text"], sentinel)
            self.assertEqual(parsed.payload["tool_exchange"][1]["text_content"], sentinel)
            self.assertEqual(len(parsed.payload["input"]), count + 1)
            payload["instructions"] = "changed"
            payload["input"][0]["text"] = "changed"
            self.assertNotEqual(parsed.payload["instructions"], "changed")
            self.assertEqual(parsed.payload["input"][0]["text"], sentinel)
            with self.assertRaises(TypeError):
                parsed.payload["instructions"] = "changed"

    def test_instructions_are_required_non_whitespace_scalar_text_without_fixed_ceiling(self):
        valid = self.request()
        invalid = (
            None,
            False,
            1,
            [],
            {},
            "",
            " \n\t\u2003",
            "left\ud800right",
        )
        for index, instructions in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(AgentToolContractValidationError):
                ContextualModelInferenceToolsRequestV3(valid | {"instructions": instructions})
        with self.assertRaises(AgentToolContractValidationError):
            ContextualModelInferenceToolsRequestV3(
                {key: value for key, value in valid.items() if key != "instructions"}
            )
        for instructions in ("x", "  x\n", "é" * 150_000):
            self.assertEqual(
                ContextualModelInferenceToolsRequestV3(
                    valid | {"instructions": instructions}
                ).payload["instructions"],
                instructions,
            )

    def test_instruction_field_does_not_widen_legacy_contracts_or_bypass_context_validation(self):
        valid = self.request()
        for legacy, version in (
            (ModelInferenceToolsRequest, 1),
            (ContextualModelInferenceToolsRequest, 1),
            (ContextualModelInferenceToolsRequestV2, 2),
        ):
            with self.subTest(legacy=legacy), self.assertRaises(AgentToolContractValidationError):
                legacy(valid | {"schema_version": version})
        invalid = [
            valid | {"schema_version": 2},
            valid | {"schema_version": True},
            valid | {"system": "alternate instruction channel"},
            valid | {"input": []},
            valid | {"input": [{"type": "text", "text": "x", "role": "system"}]},
            valid | {"tool_exchange": [proposal()]},
            valid | {"input": valid["input"] + [OptionalContextToolContractTests.artifact()] * 9},
        ]
        bad_artifact = OptionalContextToolContractTests.artifact() | {"content_object_id": "0" * 64}
        invalid.append(valid | {"input": valid["input"] + [bad_artifact]})
        for index, payload in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(AgentToolContractValidationError):
                ContextualModelInferenceToolsRequestV3(payload)

    def test_additive_package_has_exact_schema_and_unchanged_response(self):
        source = Path(__file__).resolve().parents[4] / "plugins/core.models/plugin.json"
        manifest = json.loads(source.read_text())
        packages = {
            item.contract_id: item
            for item in parse_capability_contract_packages(manifest["capabilities"]["contracts"])
        }
        package = packages[MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID]
        self.assertEqual(
            capability_contract_digest(steward_plugin_id=manifest["id"], package=package),
            MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
        )
        self.assertEqual(
            package.semantic_profile.profile_id, MODEL_INFER_CONTEXTUAL_TOOLS_V3_SEMANTIC_PROFILE_ID
        )
        self.assertEqual(
            package.request_schema.schema_id, MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID
        )
        self.assertEqual(
            package.response_schema,
            packages[MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID].response_schema,
        )
        validate_capability_contract_instance(
            package.request_schema, self.request(), budget=GENEROUS_VALIDATION_BUDGET
        )
        for value in (None, False, 1, {}, [], ""):
            with (
                self.subTest(value_type=type(value)),
                self.assertRaises(CapabilityContractInstanceValidationError),
            ):
                validate_capability_contract_instance(
                    package.request_schema,
                    self.request() | {"instructions": value},
                    budget=GENEROUS_VALIDATION_BUDGET,
                )
        compatibility = {
            "schema_id": "model.infer.tool_contract_compatibility.v1",
            "schema_version": 1,
            "provider_id": "ai.example.models",
            "model_id": "example-model",
            "contract_steward_plugin_id": manifest["id"],
            "contract_id": MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID,
            "contract_digest": MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
        }
        ModelToolContractCompatibility(compatibility)
        with self.assertRaises(AgentToolContractValidationError):
            ModelToolContractCompatibility(
                compatibility | {"contract_digest": MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST}
            )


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
