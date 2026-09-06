from __future__ import annotations

import unittest

from branespace.kernel.domain.agent_tools.json_values import tool_value_digest
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.plugin_api.contracts.agent_tools_v1 import (
    AgentToolArgumentsSchema,
    AgentToolContractValidationError,
)
from branespace.plugin_api.contracts.mcp_catalog_read_v1 import (
    McpCatalogReadRequest,
    McpCatalogReadResponse,
)
from branespace.plugin_api.contracts.mcp_tool_invoke_v1 import (
    McpToolInvokeRequest,
    McpToolInvokeResponse,
    validate_mcp_tool_invoke_response_for_request,
)


def definition(name="echo"):
    schema = AgentToolArgumentsSchema(
        {
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
            "additionalProperties": False,
        }
    )
    fields = {
        "remote_tool_id": name,
        "public_name": "Echo",
        "public_description": "",
        "arguments_schema_canonical_json": schema.canonical_json,
        "arguments_schema_digest": schema.digest,
    }
    return fields | {
        "definition_digest": tool_value_digest("agent.tool.remote_definition.v1", fields)
    }


def catalog(items=None):
    items = [definition()] if items is None else items
    return {
        "schema_version": 1,
        "status": "succeeded",
        "catalog_canonical_json": canonical_json_bytes(items).decode(),
        "observed_catalog_digest": tool_value_digest("agent.tool.remote_catalog.v1", items),
        "tool_count": len(items),
    }


def request():
    tool = definition()
    return {
        "schema_version": 1,
        "observed_catalog_digest": catalog()["observed_catalog_digest"],
        "remote_tool_id": tool["remote_tool_id"],
        "definition_digest": tool["definition_digest"],
        "arguments_schema_digest": tool["arguments_schema_digest"],
        "arguments_schema_canonical_json": tool["arguments_schema_canonical_json"],
        "arguments_canonical_json": '{"message":"hello"}',
        "request_commitment_digest": "sha256:" + "1" * 64,
    }


def response():
    sent = request()
    return {
        "schema_version": 1,
        "remote_tool_id": sent["remote_tool_id"],
        "definition_digest": sent["definition_digest"],
        "request_commitment_digest": sent["request_commitment_digest"],
        "status": "succeeded",
        "dispatch_evidence": "remote_response_received",
        "result_text": "hello",
    }


class McpContractTests(unittest.TestCase):
    def test_catalog_request_is_source_context_only_without_endpoint_or_credentials(self):
        McpCatalogReadRequest({"schema_version": 1})
        for value in (
            {},
            {"schema_version": True},
            {"schema_version": 1, "endpoint": "https://example.com/mcp"},
            {"schema_version": 1, "secret": "synthetic-secret"},
            {"schema_version": 1, "cursor": "next"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                McpCatalogReadRequest(value)

    def test_complete_catalog_and_empty_catalog_are_valid_and_immutable(self):
        for items in ([], [definition()], [definition("a"), definition("b")]):
            parsed = McpCatalogReadResponse(catalog(items))
            self.assertEqual(parsed.payload["tool_count"], len(items))
            with self.assertRaises(TypeError):
                parsed.payload["tool_count"] = 99

    def test_duplicate_reordered_and_incomplete_catalogs_never_seal_a_prefix(self):
        cases = [
            catalog([definition(), definition()]),
            catalog([definition("b"), definition("a")]),
            catalog() | {"next_cursor": "more"},
            catalog() | {"tool_count": 2},
            catalog() | {"observed_catalog_digest": "sha256:" + "0" * 64},
        ]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(AgentToolContractValidationError):
                McpCatalogReadResponse(value)

    def test_remote_schema_and_definition_digest_cannot_be_substituted(self):
        tool = definition()
        for changed in (
            tool | {"definition_digest": "sha256:" + "0" * 64},
            tool | {"arguments_schema_digest": "sha256:" + "0" * 64},
            tool | {"readOnlyHint": True},
            tool | {"public_name": "changed"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                McpCatalogReadResponse(catalog([changed]))

    def test_catalog_failures_have_only_a_closed_sanitized_code(self):
        failed = {
            "schema_version": 1,
            "status": "failed",
            "failure_code": "credential_reflection_blocked",
        }
        McpCatalogReadResponse(failed)
        for value in (
            failed | {"catalog_canonical_json": "private"},
            failed | {"failure_code": "raw error text"},
            failed | {"response_admission_digest": "sha256:" + "1" * 64},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                McpCatalogReadResponse(value)

    def test_invocation_request_revalidates_exact_schema_and_canonical_arguments(self):
        McpToolInvokeRequest(request())
        for changed in (
            {"arguments_canonical_json": '{"message":"hello","message":"other"}'},
            {"arguments_canonical_json": '{ "message":"hello"}'},
            {"arguments_canonical_json": '{"message":true}'},
            {"arguments_schema_digest": "sha256:" + "0" * 64},
            {"remote_tool_id": ""},
            {"provider_id": "hidden-route"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                McpToolInvokeRequest(request() | changed)

    def test_response_correlates_exact_request_tool_and_definition(self):
        validate_mcp_tool_invoke_response_for_request(response(), request())
        for field in ("remote_tool_id", "definition_digest", "request_commitment_digest"):
            replacement = "other-tool" if field == "remote_tool_id" else "sha256:" + "2" * 64
            with self.assertRaises(AgentToolContractValidationError):
                validate_mcp_tool_invoke_response_for_request(
                    response() | {field: replacement}, request()
                )

    def test_success_requires_response_evidence_and_bounded_text_or_canonical_json(self):
        for changed in (
            {"dispatch_evidence": "proven_no_bytes_sent"},
            {"result_canonical_json": '{ "a":1}'},
            {"failure_code": "tool_failed"},
            {"result_text": "🙂" * 17000},
            {"result_text": "a" * 40000, "result_canonical_json": '"' + "b" * 40000 + '"'},
            {"result_text": None},
            {"raw_response": "private"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                McpToolInvokeResponse(response() | changed)
        empty = response()
        del empty["result_text"]
        with self.assertRaises(AgentToolContractValidationError):
            McpToolInvokeResponse(empty)

    def test_failed_response_is_evidence_only_and_never_carries_raw_content(self):
        failed = response()
        del failed["result_text"]
        failed.update(status="failed", failure_code="tool_failed")
        # A correlated error is representable; only the host dispatch fence can
        # classify its effect, and arbitrary remote failure is not no-effect proof.
        McpToolInvokeResponse(failed)
        for changed in (
            {"result_text": "private"},
            {"isError": True},
            {"failure_code": "provider stack"},
            {"effect_certainty": "no_effect"},
            {"dispatch_evidence": "idempotent"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                McpToolInvokeResponse(failed | changed)

    def test_unsealed_output_schema_digest_rejects_and_sealed_schema_is_validated(self):
        output = {
            "type": "object",
            "properties": {"answer": {"type": "integer"}},
            "required": ["answer"],
            "additionalProperties": False,
        }
        normalized = AgentToolArgumentsSchema(output)
        result = response() | {
            "result_canonical_json": '{"answer":42}',
            "result_schema_digest": tool_value_digest(
                "agent.tool.result_schema.v1", normalized.schema
            ),
        }
        with self.assertRaises(AgentToolContractValidationError):
            validate_mcp_tool_invoke_response_for_request(result, request())
        validate_mcp_tool_invoke_response_for_request(result, request(), result_schema=output)
        with self.assertRaises(AgentToolContractValidationError):
            validate_mcp_tool_invoke_response_for_request(
                result | {"result_canonical_json": '{"answer":true}'},
                request(),
                result_schema=output,
            )


if __name__ == "__main__":
    unittest.main()
