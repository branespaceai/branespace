"""Staged interoperability with Core envelopes, policies and credential custody."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.plugin_api.contracts.mcp_catalog_read_v1 import McpCatalogReadRequest
from branespace.plugin_api.contracts.mcp_tool_invoke_v1 import (
    validate_mcp_tool_invoke_response_for_request,
)
from tests.contract.tools.remote.test_mcp_contracts import request
from tests.support.extensions.mcp_gateway import (
    TOKEN,
    Context,
    fault_server,
    load_gateway,
    reply,
    tool,
)


class McpGatewayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.runtime, cls.handlers = load_gateway(Path(cls.temp.name))
        cls.http = cls.handlers["mcp.tool.invoke"].__wrapped__.__globals__["http"]
        cls.wire = cls.handlers["mcp.tool.invoke"].__wrapped__.__globals__["wire"]

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_actual_staged_provider_discovers_pages_then_invokes_exact_text_and_json(self):
        def behavior(body, headers):
            if body["method"] == "tools/list":
                if "cursor" not in body["params"]:
                    return reply(
                        body, {"resultType": "complete", "tools": [tool("z")], "nextCursor": "next"}
                    )
                return reply(body, {"resultType": "complete", "tools": [tool("a")]})
            return reply(
                body,
                {
                    "resultType": "complete",
                    "content": [{"type": "text", "text": "héllo\nworld"}],
                    "structuredContent": {"answer": 42},
                },
            )

        with fault_server(self.http, behavior) as seen:
            catalog_context = Context(
                commitment=McpCatalogReadRequest({"schema_version": 1}).digest
            )
            catalog = self.handlers["mcp.catalog.read"]({"schema_version": 1}, catalog_context)
            self.assertEqual(catalog["status"], "succeeded")
            definitions = json.loads(catalog["catalog_canonical_json"])
            self.assertEqual([item["remote_tool_id"] for item in definitions], ["a", "z"])
            selected = definitions[0]
            sent = request() | {
                key: selected[key]
                for key in (
                    "remote_tool_id",
                    "definition_digest",
                    "arguments_schema_digest",
                    "arguments_schema_canonical_json",
                )
            }
            sent["observed_catalog_digest"] = catalog["observed_catalog_digest"]
            context = Context()
            result = self.handlers["mcp.tool.invoke"](sent, context)
            validate_mcp_tool_invoke_response_for_request(result, sent)
            self.assertEqual(result["result_text"], "héllo\nworld")
            self.assertEqual(result["result_canonical_json"], '{"answer":42}')
            self.assertEqual(context.calls, ["schema", "mark"])
            self.assertEqual(catalog_context.calls, ["mark"])
            self.assertEqual(
                [row[2]["method"] for row in seen], ["tools/list", "tools/list", "tools/call"]
            )
            self.assertEqual(len({row[2]["id"] for row in seen}), 3)
            for path, headers, body in seen:
                self.assertEqual(path, "/endpoint")
                self.assertEqual(headers["MCP-Protocol-Version"], "2026-07-28")
                self.assertEqual(headers["Mcp-Method"], body["method"])
                self.assertNotIn("Mcp-Session-Id", headers)
                self.assertNotIn("Authorization", headers)
                self.assertEqual(
                    body["params"]["_meta"]["io.modelcontextprotocol/clientCapabilities"], {}
                )

    def test_registered_gateway_accepts_the_ordinary_host_invocation_envelope(self):
        from branespace.kernel.domain.capabilities.capability_invocations import (
            CapabilityInvocationRequestEnvelope,
        )
        from branespace.kernel.domain.tools.remote.catalog import McpCatalogReadResponse
        from tests.support.extensions.mcp_gateway import PLUGIN

        def envelope(capability, payload):
            role = "catalog" if capability == "mcp.catalog.read" else "invoke"
            provider = PLUGIN + "." + role + ".v20260728"
            return CapabilityInvocationRequestEnvelope(
                invocation_id="7db2d3e4-aaaa-4abc-9def-123456789012",
                command_name="kernel.agent_tools.catalog.discover"
                if role == "catalog"
                else "agent.run.tool_use",
                command_origin="local.cli",
                caller_plugin_id="ai.branespace.core.remote_tool_catalog_caller"
                if role == "catalog"
                else "ai.branespace.fixture.engine",
                capability_name=capability,
                requested_provider_id=provider,
                selected_provider_id=provider,
                selected_provider_plugin_id=PLUGIN,
                selected_capability_name=capability,
                selected_risk_class="high" if role == "catalog" else "critical",
                payload=payload,
            )

        def behavior(body, _):
            return reply(
                body,
                {"tools": [tool()]}
                if body["method"] == "tools/list"
                else {"content": [{"type": "text", "text": "ok"}]},
            )

        with fault_server(self.http, behavior) as seen:
            context = Context(commitment=McpCatalogReadRequest({"schema_version": 1}).digest)
            catalog = McpCatalogReadResponse(
                self.handlers["mcp.catalog.read"](
                    envelope("mcp.catalog.read", {"schema_version": 1}),
                    context,
                )
            )
            self.assertEqual(catalog.payload["status"], "succeeded")
            self.assertEqual(context.calls, ["mark"])
            sent = request()
            context = Context()
            response = self.handlers["mcp.tool.invoke"](envelope("mcp.tool.invoke", sent), context)
            validate_mcp_tool_invoke_response_for_request(response, sent)
            self.assertEqual(response["status"], "succeeded")
            self.assertEqual(context.calls, ["schema", "mark"])
            self.assertEqual([row[2]["method"] for row in seen], ["tools/list", "tools/call"])

    def test_host_finite_guard_blocks_wrapped_bearers_on_actual_catalog_and_invoke_returns(self):
        from branespace.kernel.domain.governance.credential_response_policy import (
            require_unreflected_credential_response,
        )
        from tests.contract.tools.remote.test_credential_response_policy import (
            escape_html_ascii,
            escape_percent_bytes,
        )

        class GuardedContext(Context):
            # Actual host policy; marker and credential authority remain fixture-only.
            def admit_bearer_response(self, raw):
                require_unreflected_credential_response(
                    private_value=TOKEN.encode(), response=raw, maximum_bytes=1_048_576
                )
                return super().admit_bearer_response(raw)

        for encode in (escape_percent_bytes, escape_html_ascii):
            reflected = encode(TOKEN.encode()).decode()
            with (
                self.subTest(encoding=encode.__name__),
                fault_server(
                    self.http,
                    lambda body, _, reflected=reflected: reply(
                        body,
                        {
                            "tools": [tool() | {"description": reflected}],
                            "content": [{"type": "text", "text": reflected}],
                        },
                    ),
                ) as seen,
            ):
                context = GuardedContext("static_bearer")
                with self.assertRaisesRegex(RuntimeError, "^mcp_outcome_unknown$"):
                    self.handlers["mcp.tool.invoke"](request(), context)
                self.assertEqual(context.responses, [])
                catalog_context = GuardedContext(
                    "static_bearer", McpCatalogReadRequest({"schema_version": 1}).digest
                )
                result = self.handlers["mcp.catalog.read"]({"schema_version": 1}, catalog_context)
                self.assertEqual(set(result), {"schema_version", "status", "failure_code"})
                self.assertEqual(result["status"], "failed")
                self.assertEqual(catalog_context.responses, [])
                self.assertEqual(len(seen), 2)

    def test_safe_raw_gateway_response_does_not_authorize_a_reflecting_normalized_return(self):
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.domain.governance.credential_response_policy import (
            CredentialReflectionBlocked,
            require_unreflected_credential_response,
        )

        # Inject a bad normalization after safe wire bytes, then independently
        # check it at the host boundary. This is not a production context issuer.
        with fault_server(
            self.http, lambda body, _: reply(body, {"content": [{"type": "text", "text": "safe"}]})
        ) as seen:
            context = Context("static_bearer")
            original = self.wire.invocation_result

            def reflected(value, sent):
                return dict(original(value, sent)) | {"result_text": TOKEN}

            with patch.object(self.wire, "invocation_result", side_effect=reflected):
                candidate = self.handlers["mcp.tool.invoke"](request(), context)
            require_unreflected_credential_response(
                private_value=TOKEN.encode(), response=context.responses[0], maximum_bytes=1_048_576
            )
            with self.assertRaises(CredentialReflectionBlocked):
                require_unreflected_credential_response(
                    private_value=TOKEN.encode(),
                    response=canonical_json_bytes(candidate),
                    maximum_bytes=65_536,
                )
            self.assertEqual(len(seen), 1)

    def test_bearer_catalog_admits_all_page_bytes_once_and_keeps_annotations_inert(self):
        def behavior(body, _):
            if "cursor" not in body["params"]:
                return reply(body, {"tools": [tool("a")], "nextCursor": "next"})
            return reply(body, {"tools": [tool("b")]})

        with fault_server(self.http, behavior) as seen:
            context = Context("static_bearer", McpCatalogReadRequest({"schema_version": 1}).digest)
            result = self.handlers["mcp.catalog.read"]({"schema_version": 1}, context)
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(context.calls, ["mark", "secret", "admit"])
            self.assertEqual(len(seen), 2)
            self.assertEqual(context.responses[0].count(b"HTTP/1.1 200"), 2)
            self.assertNotIn("readOnlyHint", result["catalog_canonical_json"])
            policies = self.runtime.function_tool_contributions[0].policies
            invoke = next(
                item for item in policies if item.payload["capability_name"] == "mcp.tool.invoke"
            )
            self.assertEqual(invoke.payload["risk_floor"], "critical")
            self.assertEqual(invoke.payload["effect_floor"], "unclassified_external")

    @contextmanager
    def _structured_response(
        self, raw_value, *, text="Synthetic text", transport="application/json"
    ):
        """Actual staged handler/parser, with no sockets or production authority."""
        context, posts = Context("oauth_bearer"), []

        @contextmanager
        def post(endpoint, body, headers, budget, before_connect, *, observed_raw):
            before_connect()
            sent = json.loads(body)
            self.assertEqual(sent["method"], "tools/call")
            posts.append(sent["method"])
            content = json.dumps([{"type": "text", "text": text}], ensure_ascii=False)
            result = '{"content":' + content + ',"structuredContent":' + raw_value + "}"
            raw = (
                '{"jsonrpc":"2.0","id":' + json.dumps(sent["id"]) + ',"result":' + result + "}"
            ).encode()
            if transport == "text/event-stream":
                raw = b"event: message\ndata: " + raw + b"\n\n"
            observed_raw.extend(raw)

            class Response:
                status = 200
                content_type = transport

                def body(self):
                    for offset in range(0, len(raw), 17):
                        yield raw[offset : offset + 17]

            yield Response()

        with (
            patch.object(self.http, "prepare_endpoint", return_value=object()),
            patch.object(self.http, "post", post),
        ):
            yield context, posts
        self.assertEqual(posts, ["tools/call"])
        self.assertEqual(context.calls, ["schema", "mark", "oauth", "admit"])

    def test_decimal_text_does_not_satisfy_a_sealed_result_schema(self):
        with self._structured_response('{"score":0.875}', text="") as (context, _):
            result = self.handlers["mcp.tool.invoke"](request(), context)
        self.assertEqual(result["result_text"], 'MCP structured content (JSON):\n{"score":0.875}')
        schema = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
        with self.assertRaisesRegex(ValueError, "^result_schema_digest_mismatch$"):
            validate_mcp_tool_invoke_response_for_request(result, request(), result_schema=schema)

    def test_decimal_text_preserves_raw_and_normalized_bearer_reflection_guards(self):
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.domain.governance.credential_response_policy import (
            CredentialReflectionBlocked,
            require_unreflected_credential_response,
        )

        raw_value = '{"score":0.5,"reflected":' + json.dumps(TOKEN) + "}"
        with (
            self._structured_response(raw_value) as (context, _),
            self.assertRaisesRegex(RuntimeError, "^mcp_outcome_unknown$"),
        ):
            self.handlers["mcp.tool.invoke"](request(), context)
        self.assertEqual(context.responses, [])

        original = self.wire.invocation_result

        def reflected(value, sent):
            return dict(original(value, sent)) | {"result_text": TOKEN}

        with (
            self._structured_response('{"score":0.5}') as (context, _),
            patch.object(self.wire, "invocation_result", side_effect=reflected),
        ):
            candidate = self.handlers["mcp.tool.invoke"](request(), context)
        require_unreflected_credential_response(
            private_value=TOKEN.encode(), response=context.responses[0], maximum_bytes=1_048_576
        )
        with self.assertRaises(CredentialReflectionBlocked):
            require_unreflected_credential_response(
                private_value=TOKEN.encode(),
                response=canonical_json_bytes(candidate),
                maximum_bytes=65_536,
            )


if __name__ == "__main__":
    unittest.main()
