from __future__ import annotations

import json
import unittest
from pathlib import Path
from uuid import UUID

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
    CapabilityContractSchema,
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.models.model_inference_tools import (
    ContextualModelInferenceToolsRequestV3,
)
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.definitions import AgentToolDefinition
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.plugin_api.contracts.models.infer_contextual_tools_v4 import (
    MAX_OPERATION_ARGUMENT_BYTES,
    MAX_OPERATION_RESULT_BYTES,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST,
    ContextualModelInferenceToolsRequestV4,
    ModelAssistantOutput,
    ModelInferenceUnifiedToolsResponse,
    ModelMalformedProposal,
    ModelUnifiedToolProposal,
    UnifiedOperationArgumentsSchema,
    create_unified_operation_definition,
    unified_tool_definition_set_digest,
    validate_unified_tool_definitions,
    validate_unified_tool_exchange,
)

ROOT = Path(__file__).resolve().parents[4]
DIGEST = "sha256:" + "1" * 64
OTHER = "sha256:" + "2" * 64
BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=20_000,
    max_depth=32,
    max_string_utf8_bytes=MAX_OPERATION_RESULT_BYTES,
    max_array_items=1024,
    max_integer_bits=64,
)


def schema(maximum=MAX_OPERATION_ARGUMENT_BYTES):
    return {
        "type": "object",
        "properties": {"query": {"type": "string", "minLength": 1, "maxLength": maximum}},
        "required": ["query"],
        "additionalProperties": False,
    }


def operation(alias="operation_0001"):
    return create_unified_operation_definition(
        tool_alias=alias,
        public_name="Selected operation",
        public_description="The already selected operation.",
        arguments_schema=UnifiedOperationArgumentsSchema(schema()),
    )


def saved(alias="tool_0001"):
    return AgentToolDefinition.create(
        tool_alias=alias,
        public_name="Saved integration",
        public_description="Saved integration operation.",
        arguments_schema=AgentToolArgumentsSchema(schema(65536)),
    ).payload


def exchange(alias="operation_0001", number=1, query="query", result=None):
    common = {"schema_version": 1, "model_call_id": str(UUID(int=number)), "tool_alias": alias}
    return [
        dict(
            common,
            kind="proposal",
            arguments_canonical_json=canonical_json_bytes({"query": query}).decode(),
        ),
        dict(
            common,
            kind="success",
            settlement="succeeded",
            content_class="canonical_json",
            canonical_json_content=canonical_json_bytes(result or {"answer": "answer"}).decode(),
        ),
    ]


def request(definitions=None, history=None):
    definitions = [operation()] if definitions is None else definitions
    return {
        "schema_version": 4,
        "instructions": "Choose only a relevant operation.",
        "input": [{"type": "text", "text": "Current task"}],
        "model": {"requested_model_id": "example"},
        "generation": {},
        "metadata": {},
        "tool_definitions": definitions,
        "tool_definition_set_digest": unified_tool_definition_set_digest(
            DIGEST, OTHER, definitions
        ),
        "tool_exchange": history or [],
    }


class UnifiedToolsContractTests(unittest.TestCase):
    def test_all_saved_and_native_definitions_have_one_complete_catalogue(self):
        definitions = [operation(f"operation_{i:04d}") for i in range(1, 6)] + [
            saved(f"tool_{i:04d}") for i in range(1, 33)
        ]
        admitted = ContextualModelInferenceToolsRequestV4.from_payload(request(definitions))
        self.assertEqual(len(admitted.payload["tool_definitions"]), 37)
        self.assertEqual(admitted.payload["tool_definitions"][-1], definitions[-1])
        for invalid in (
            definitions + [saved()],
            list(reversed(definitions)),
            [operation(), operation()],
        ):
            with self.assertRaises(AgentToolContractValidationError):
                validate_unified_tool_definitions(invalid)
        with self.assertRaises(AgentToolContractValidationError):
            operation("operation_0006")

    def test_definition_and_catalogue_digests_are_exact(self):
        definition = dict(operation())
        for field, value in [
            ("definition_digest", OTHER),
            ("arguments_schema_digest", OTHER),
            ("public_name", "Other purpose"),
        ]:
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                validate_unified_tool_definitions([definition | {field: value}])
        first = unified_tool_definition_set_digest(DIGEST, OTHER, [definition])
        self.assertNotEqual(first, unified_tool_definition_set_digest(OTHER, OTHER, [definition]))
        self.assertNotEqual(first, unified_tool_definition_set_digest(DIGEST, DIGEST, [definition]))
        self.assertNotEqual(first, unified_tool_definition_set_digest(DIGEST, OTHER, []))

    def test_native_schema_is_closed_bounded_and_canonical(self):
        for invalid in (
            schema() | {"additionalProperties": True},
            schema(MAX_OPERATION_ARGUMENT_BYTES + 1),
            {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        ):
            with self.assertRaises(AgentToolContractValidationError):
                UnifiedOperationArgumentsSchema(invalid)
        with self.assertRaises(AgentToolContractValidationError):
            UnifiedOperationArgumentsSchema.from_canonical_json(json.dumps(schema(), indent=2))
        with self.assertRaises(AgentToolContractValidationError):
            UnifiedOperationArgumentsSchema(schema()).parse_arguments(
                '{"query":"one","query":"two"}'
            )

    def test_native_argument_bound_does_not_widen_saved_aliases(self):
        definition = operation()
        query = "x" * (MAX_OPERATION_ARGUMENT_BYTES - len('{"query":""}'))
        frames = exchange(query=query)
        validate_unified_tool_exchange(frames, [definition])
        with self.assertRaises(AgentToolContractValidationError):
            validate_unified_tool_exchange(exchange(query=query + "x"), [definition])
        with self.assertRaises(AgentToolContractValidationError):
            validate_unified_tool_exchange(exchange("tool_0001", query="x" * 65536), [saved()])

    def test_native_result_bound_and_saved_result_bound_are_independent(self):
        result = {"answer": "x" * (MAX_OPERATION_RESULT_BYTES - len('{"answer":""}'))}
        validate_unified_tool_exchange(exchange(result=result), [operation()])
        with self.assertRaises(AgentToolContractValidationError):
            validate_unified_tool_exchange(
                exchange(result={"answer": result["answer"] + "x"}), [operation()]
            )
        with self.assertRaises(AgentToolContractValidationError):
            validate_unified_tool_exchange(
                exchange("tool_0001", result={"answer": "x" * 65536}), [saved()]
            )
        frames = exchange()
        frames[1].pop("canonical_json_content")
        frames[1] |= {
            "content_class": "text",
            "text_content": "Native raw text is not typed evidence",
        }
        with self.assertRaises(AgentToolContractValidationError):
            validate_unified_tool_exchange(frames, [operation()])

    def test_outer_1024_entries_do_not_inherit_legacy_256_array_limit(self):
        frames = [item for i in range(1, 513) for item in exchange(number=i)]
        self.assertEqual(len(validate_unified_tool_exchange(frames, [operation()])), 1024)
        with self.assertRaises(AgentToolContractValidationError):
            validate_unified_tool_exchange(frames + exchange(number=513), [operation()])

    def test_aggregate_encoded_exchange_bytes_are_bounded(self):
        result = {"answer": "x" * 3_000_000}
        frames = [item for i in range(1, 7) for item in exchange(number=i, result=result)]
        with self.assertRaises(AgentToolContractValidationError):
            validate_unified_tool_exchange(frames, [operation()])

    def test_correlation_and_terminal_failure_are_preserved(self):
        frames = exchange()
        failure = dict(frames[1])
        failure.pop("content_class")
        failure.pop("canonical_json_content")
        failure |= {
            "kind": "failure",
            "settlement": "failed",
            "failure_kind": "failed",
            "effect_certainty": "no_effect",
            "stage": "response",
            "recovery": "stop",
            "diagnostic_code": "provider_failed",
        }
        validate_unified_tool_exchange([frames[0], failure], [operation()])
        for invalid in (
            [frames[0]],
            [frames[1]],
            frames + frames,
            [frames[0], failure | {"recovery": "continue"}],
            [frames[0], failure] + exchange(number=2),
            [frames[0], failure | {"effect_certainty": "outcome_unknown"}],
        ):
            with self.assertRaises(AgentToolContractValidationError):
                validate_unified_tool_exchange(invalid, [operation()])

    def test_v4_preserves_context_validation_and_does_not_widen_v3(self):
        good = request()
        ContextualModelInferenceToolsRequestV4.from_payload(good)
        for changed in (
            {"schema_version": 3},
            {"instructions": "  "},
            {"instructions": "\ud800"},
            {"provider_id": "invented"},
            {"input": []},
        ):
            with self.subTest(changed=changed), self.assertRaises(AgentToolContractValidationError):
                ContextualModelInferenceToolsRequestV4.from_payload(good | changed)
        with self.assertRaises(AgentToolContractValidationError):
            ContextualModelInferenceToolsRequestV3.from_payload(good | {"schema_version": 3})

    def test_response_v2_keeps_untrusted_proposals_separate(self):
        response = {
            "schema_version": 2,
            "response_kind": "tool_proposal",
            "proposal": {
                "tool_alias": "operation_0001",
                "arguments_json": "x" * MAX_OPERATION_ARGUMENT_BYTES,
            },
        }
        self.assertIsInstance(
            ModelInferenceUnifiedToolsResponse.from_payload(response).result,
            ModelUnifiedToolProposal,
        )
        assistant = {
            "schema_version": 2,
            "response_kind": "assistant",
            "assistant_text": "Complete",
            "stop_reason": "complete",
        }
        self.assertIsInstance(
            ModelInferenceUnifiedToolsResponse(assistant).result, ModelAssistantOutput
        )
        self.assertIsInstance(
            ModelInferenceUnifiedToolsResponse(
                {
                    "schema_version": 2,
                    "response_kind": "malformed_proposal",
                    "malformed_reason": "proposal_batch_unsupported",
                }
            ).result,
            ModelMalformedProposal,
        )
        for invalid in (
            response | {"schema_version": 1},
            response | {"assistant_text": "mixed"},
            assistant | {"proposal": response["proposal"]},
            response
            | {
                "proposal": response["proposal"]
                | {"arguments_json": "x" * (MAX_OPERATION_ARGUMENT_BYTES + 1)}
            },
        ):
            with self.assertRaises(AgentToolContractValidationError):
                ModelInferenceUnifiedToolsResponse(invalid)

    def test_additive_package_digest_and_reused_agent_request_response(self):
        model_manifest = json.loads((ROOT / "plugins/core.models/plugin.json").read_text())
        agent_manifest = json.loads((ROOT / "plugins/core.agent_runtime/plugin.json").read_text())
        model = next(
            p
            for p in model_manifest["capabilities"]["contracts"]
            if p["contract_id"] == "model.infer.contextual_tools.v4"
        )
        package = parse_capability_contract_packages([model])[0]
        self.assertEqual(
            capability_contract_digest(steward_plugin_id=model_manifest["id"], package=package),
            MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST,
        )
        validate_capability_contract_instance(
            package.request_schema.schema, request(), budget=BUDGET
        )
        agents = {p["contract_id"]: p for p in agent_manifest["capabilities"]["contracts"]}
        prefix = "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v"
        for field in ("request_schema", "response_schema"):
            self.assertEqual(agents[prefix + "3"][field], agents[prefix + "4"][field])

    def test_new_declaration_ceiling_does_not_widen_old_instance_schema(self):
        old = CapabilityContractSchema(
            "example.request.v1",
            "branespace.closed_json_schema.v1",
            {"type": "string", "maxLength": 1048576},
        )
        with self.assertRaises(ValueError):
            validate_capability_contract_instance(old.schema, "x" * 1048577, budget=BUDGET)
        CapabilityContractSchema(
            "example.request.v2",
            "branespace.closed_json_schema.v1",
            {"type": "string", "maxLength": MAX_OPERATION_RESULT_BYTES},
        )
        with self.assertRaises(ValueError):
            CapabilityContractSchema(
                "example.request.v3",
                "branespace.closed_json_schema.v1",
                {"type": "string", "maxLength": MAX_OPERATION_RESULT_BYTES + 1},
            )
