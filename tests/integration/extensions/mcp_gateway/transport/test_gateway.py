from __future__ import annotations

import json
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch

from branespace.plugin_api.contracts.mcp_catalog_read_v1 import McpCatalogReadRequest
from branespace.plugin_api.contracts.mcp_tool_invoke_v1 import (
    McpToolInvokeResponse,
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

    def test_catalog_projects_standard_mcp_metadata_into_bounded_host_definitions(self):
        from branespace.plugin_api.contracts.agent_tools_v1 import AgentToolArgumentsSchema

        remote = tool() | {
            "description": "é" * 1100,
            "inputSchema": {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "Text", "minLength": 2},
                },
                "required": ["message"],
            },
            "outputSchema": {"type": "object", "properties": {"answer": {"type": "number"}}},
        }
        with fault_server(self.http, lambda body, _: reply(body, {"tools": [remote]})):
            context = Context("oauth_bearer", McpCatalogReadRequest({"schema_version": 1}).digest)
            result = self.handlers["mcp.catalog.read"]({"schema_version": 1}, context)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(context.calls, ["mark", "oauth", "admit"])
        definition = json.loads(result["catalog_canonical_json"])[0]
        schema = AgentToolArgumentsSchema.from_canonical_json(
            definition["arguments_schema_canonical_json"]
        )
        expected = AgentToolArgumentsSchema(
            {
                "type": "object",
                "properties": {"message": {"type": "string", "minLength": 2}},
                "required": ["message"],
                "additionalProperties": False,
            }
        )
        self.assertEqual(schema.canonical_json, expected.canonical_json)
        self.assertEqual(definition["arguments_schema_digest"], expected.digest)
        self.assertLessEqual(len(definition["public_description"].encode()), 2048)
        self.assertTrue(definition["public_description"].endswith(" [truncated]"))
        # Output metadata neither widens the contract nor enters its identity.
        projected, _ = self.wire.catalog_page({"tools": [remote | {"outputSchema": {}}]})
        self.assertEqual(projected[0]["arguments_schema_digest"], expected.digest)
        self.assertNotIn("outputSchema", definition)
        self.assertNotIn("result_schema_digest", definition)

    def test_schema_projection_preserves_nested_constraints_and_closes_objects(self):
        remote = tool() | {
            "inputSchema": {
                "type": "object",
                "additionalProperties": True,
                "properties": {
                    "rows": {
                        "type": "array",
                        "title": "Rows",
                        "maxItems": 3,
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string", "title": "Name", "enum": ["a", "b"]},
                            },
                        },
                    },
                },
            }
        }
        definitions, _ = self.wire.catalog_page({"tools": [remote]})
        schema = json.loads(definitions[0]["arguments_schema_canonical_json"])
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(schema["required"], [])
        rows = schema["properties"]["rows"]
        self.assertEqual(rows["maxItems"], 3)
        self.assertIs(rows["items"]["additionalProperties"], False)
        self.assertEqual(rows["items"]["properties"]["name"]["enum"], ["a", "b"])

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
        from branespace.kernel.domain.remote_tools.catalog import McpCatalogReadResponse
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

    def test_static_and_oauth_fixture_bearers_follow_marker_and_exact_raw_admission(self):
        for authentication, accessor in (("static_bearer", "secret"), ("oauth_bearer", "oauth")):
            with (
                self.subTest(authentication=authentication),
                fault_server(
                    self.http,
                    lambda body, _: reply(body, {"content": [{"type": "text", "text": "ok"}]}),
                ) as seen,
            ):
                context = Context(authentication)
                result = self.handlers["mcp.tool.invoke"](request(), context)
                self.assertEqual(result["status"], "succeeded")
                self.assertEqual(context.calls, ["schema", "mark", accessor, "admit"])
                self.assertEqual(seen[0][1]["Authorization"], "Bearer " + TOKEN)
                self.assertIn(b"HTTP/1.1 200", context.responses[0])
                self.assertNotIn(TOKEN, repr(result))

    def test_opaque_oauth_token_reaches_the_server_unchanged(self):
        opaque = "fixture-user:fixture-grant:fixture-secret"
        with (
            patch("tests.support.extensions.mcp_gateway.TOKEN", opaque),
            fault_server(
                self.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": "ok"}]}),
            ) as seen,
        ):
            context = Context("oauth_bearer")
            result = self.handlers["mcp.tool.invoke"](request(), context)
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(seen[0][1]["Authorization"], "Bearer " + opaque)
            self.assertEqual(context.calls, ["schema", "mark", "oauth", "admit"])
            self.assertNotIn(opaque, repr(result))

    def test_response_admission_refusal_never_releases_catalog_or_tool_results(self):
        with fault_server(
            self.http,
            lambda body, _: reply(
                body, {"tools": [tool()], "content": [{"type": "text", "text": TOKEN}]}
            ),
        ) as seen:
            context = Context("static_bearer")
            with self.assertRaisesRegex(RuntimeError, "^mcp_outcome_unknown$"):
                self.handlers["mcp.tool.invoke"](request(), context)
            context = Context("static_bearer", McpCatalogReadRequest({"schema_version": 1}).digest)
            result = self.handlers["mcp.catalog.read"]({"schema_version": 1}, context)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(set(result), {"schema_version", "status", "failure_code"})
            self.assertEqual(len(seen), 2)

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

    def test_streamed_progress_is_discarded_and_one_correlated_result_is_released(self):
        def behavior(body, _):
            notification = {
                "jsonrpc": "2.0",
                "method": "notifications/progress",
                "params": {"progress": 0.5, "message": "discard me"},
            }
            final = {
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {"content": [{"type": "text", "text": "streamed"}]},
            }
            data = (
                b": comment\r\n\r\n"
                + b"data: "
                + json.dumps(notification).encode()
                + b"\r\n\r\n"
                + b"event: message\ndata: "
                + json.dumps(final).encode()
                + b"\n\n"
            )
            return 200, "text/event-stream", data, []

        with fault_server(self.http, behavior) as seen:
            result = self.handlers["mcp.tool.invoke"](request(), Context())
            self.assertEqual(result["result_text"], "streamed")
            self.assertNotIn("discard me", repr(result))
            self.assertEqual(len(seen), 1)

    def test_post_dispatch_faults_never_retry_or_claim_no_effect(self):
        cases = {
            "redirect": lambda body, _: (
                307,
                "application/json",
                b"{}",
                [("Location", "https://elsewhere.invalid/mcp")],
            ),
            "unauthorized": lambda body, _: (401, "application/json", b"{}", []),
            "disconnect": lambda body, _: (None, "", b"", []),
            "malformed": lambda body, _: (200, "application/json", b'{"jsonrpc":', []),
            "duplicate": lambda body, _: (
                200,
                "application/json",
                b'{"jsonrpc":"2.0","jsonrpc":"2.0"}',
                [],
            ),
            "wrong_id": lambda body, _: reply(body | {"id": "another"}, {"content": []}),
            "input_required": lambda body, _: reply(
                body, {"resultType": "input_required", "inputRequests": {}}
            ),
            "image": lambda body, _: reply(
                body,
                {
                    "content": [
                        {"type": "text", "text": "no prefix"},
                        {"type": "image", "data": "AA==", "mimeType": "image/png"},
                    ]
                },
            ),
            "nonfinite": lambda body, _: reply(body, {"content": [], "structuredContent": 1e309}),
            "oversized_result": lambda body, _: reply(
                body, {"content": [{"type": "text", "text": "x" * 65_537}]}
            ),
            "oversized_wire": lambda body, _: (200, "application/json", b"x" * 1_048_577, []),
            "list_changed": lambda body, _: (
                200,
                "text/event-stream",
                b'data: {"jsonrpc":"2.0","method":"notifications/tools/list_changed"}\n\n',
                [],
            ),
            "server_request": lambda body, _: (
                200,
                "text/event-stream",
                b'data: {"jsonrpc":"2.0","id":"server-call","method":"sampling/createMessage"}\n\n',
                [],
            ),
        }
        for name, behavior in cases.items():
            with self.subTest(fault=name), fault_server(self.http, behavior) as seen:
                context = Context("static_bearer")
                with self.assertRaisesRegex(RuntimeError, "^mcp_outcome_unknown$"):
                    self.handlers["mcp.tool.invoke"](request(), context)
                self.assertEqual(len(seen), 1)
                self.assertEqual(context.calls.count("mark"), 1)
                self.assertEqual(context.calls.count("secret"), 1)

    def test_correlated_remote_errors_are_metadata_only_response_evidence(self):
        def protocol_error(body, _):
            return (
                200,
                "application/json",
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "error": {
                        "code": -32602,
                        "message": "private diagnostic",
                        "data": {"raw": "private"},
                    },
                },
                [],
            )

        for behavior in (
            protocol_error,
            lambda body, _: reply(
                body, {"isError": True, "content": [{"type": "text", "text": "private"}]}
            ),
        ):
            with fault_server(self.http, behavior) as seen:
                result = self.handlers["mcp.tool.invoke"](request(), Context())
                validate_mcp_tool_invoke_response_for_request(result, request())
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["dispatch_evidence"], "remote_response_received")
                self.assertNotIn("effect_certainty", result)
                self.assertNotIn("private", repr(result))
                self.assertEqual(len(seen), 1)

    def test_failed_marker_and_schema_substitution_produce_no_request_or_secret_access(self):
        with fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen:
            context = Context("static_bearer")
            context.reject_marker = True
            with self.assertRaisesRegex(RuntimeError, "^mcp_outcome_unknown$"):
                self.handlers["mcp.tool.invoke"](request(), context)
            self.assertEqual(context.calls, ["schema", "mark"])
            self.assertEqual(seen, [])
            context = Context("static_bearer")
            context.schema = object()
            result = self.handlers["mcp.tool.invoke"](request(), context)
            self.assertEqual(result["dispatch_evidence"], "proven_no_bytes_sent")
            self.assertEqual(context.calls, ["schema"])
            self.assertEqual(seen, [])

    def test_missing_invalid_or_expired_marker_acknowledgements_release_nothing(self):
        with fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen:
            for deadline in (
                None,
                True,
                float(time.monotonic_ns()),
                0,
                time.monotonic_ns() - 1,
                2**63,
            ):
                for authentication in ("none", "static_bearer", "oauth_bearer"):
                    with self.subTest(deadline=deadline, authentication=authentication):
                        context = Context(authentication)
                        context.deadline_ns = deadline
                        with self.assertRaisesRegex(RuntimeError, "^mcp_outcome_unknown$"):
                            self.handlers["mcp.tool.invoke"](request(), context)
                        self.assertEqual(context.calls, ["schema", "mark"])
                        self.assertEqual(seen, [])

    def test_short_host_deadline_bounds_the_request_and_every_catalog_page(self):
        for catalog in (False, True):
            started, release = Event(), Event()

            def behavior(body, _, *, catalog=catalog, started=started, release=release):
                if catalog and "cursor" not in body["params"]:
                    return reply(body, {"tools": [tool("a")], "nextCursor": "next"})
                started.set()
                release.wait(timeout=1)
                return reply(
                    body, {"tools": [tool("b")], "content": [{"type": "text", "text": "too late"}]}
                )

            with self.subTest(catalog=catalog), fault_server(self.http, behavior) as seen:
                commitment = (
                    McpCatalogReadRequest({"schema_version": 1}).digest
                    if catalog
                    else request()["request_commitment_digest"]
                )
                context = Context("static_bearer", commitment)
                context.deadline_ns = time.monotonic_ns() + 200_000_000
                try:
                    if catalog:
                        result = self.handlers["mcp.catalog.read"]({"schema_version": 1}, context)
                        self.assertEqual(result["status"], "failed")
                        self.assertEqual(set(result), {"schema_version", "status", "failure_code"})
                    else:
                        with self.assertRaisesRegex(RuntimeError, "^mcp_outcome_unknown$"):
                            self.handlers["mcp.tool.invoke"](request(), context)
                    self.assertTrue(started.is_set())
                    self.assertEqual(len(seen), 2 if catalog else 1)
                    self.assertEqual(context.calls.count("mark"), 1)
                    self.assertEqual(context.calls.count("secret"), 1)
                    self.assertNotIn("admit", context.calls)
                finally:
                    release.set()

    def test_pagination_and_schema_faults_publish_no_catalog_prefix(self):
        cases = {
            "duplicate": lambda body, _: reply(body, {"tools": [tool(), tool()]}),
            "repeated_cursor": lambda body, _: reply(
                body, {"tools": [tool()], "nextCursor": "repeat"}
            ),
            "unclosed_pages": lambda body, _: reply(body, {"tools": [], "nextCursor": body["id"]}),
            "too_many_tools": lambda body, _: reply(
                body, {"tools": [tool(str(i)) for i in range(129)]}
            ),
            "unsupported_schema": lambda body, _: reply(
                body,
                {
                    "tools": [
                        tool()
                        | {
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "value": {
                                        "type": "string",
                                        "description": "Text",
                                        "pattern": "^x",
                                    },
                                },
                            }
                        }
                    ]
                },
            ),
            "header_extension": lambda body, _: reply(
                body,
                {
                    "tools": [
                        tool()
                        | {
                            "inputSchema": json.loads(request()["arguments_schema_canonical_json"])
                            | {"x-mcp-header": "Uncommitted"}
                        }
                    ]
                },
            ),
            "malformed_output_schema": lambda body, _: reply(
                body, {"tools": [tool() | {"outputSchema": False}]}
            ),
            "unknown_schema_dialect": lambda body, _: reply(
                body,
                {
                    "tools": [
                        tool()
                        | {
                            "inputSchema": {
                                "type": "object",
                                "$schema": "https://example.invalid/schema",
                            }
                        }
                    ]
                },
            ),
            "schema_valued_additional_properties": lambda body, _: reply(
                body,
                {
                    "tools": [
                        tool()
                        | {
                            "inputSchema": {
                                "type": "object",
                                "additionalProperties": {"type": "string"},
                            }
                        }
                    ]
                },
            ),
            "malformed_annotation": lambda body, _: reply(
                body, {"tools": [tool() | {"inputSchema": {"type": "object", "title": 3}}]}
            ),
        }
        for name, behavior in cases.items():
            with self.subTest(fault=name), fault_server(self.http, behavior) as seen:
                context = Context(
                    "static_bearer", McpCatalogReadRequest({"schema_version": 1}).digest
                )
                result = self.handlers["mcp.catalog.read"]({"schema_version": 1}, context)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(set(result), {"schema_version", "status", "failure_code"})
                self.assertLessEqual(len(seen), 16)
                self.assertEqual(context.calls.count("mark"), 1)
                self.assertEqual(context.calls.count("secret"), 1)
                # Rejected metadata still needs a raw reflection scan. This
                # handle grants no normalized catalog custody or publication.
                self.assertEqual(context.calls.count("admit"), 1)
                self.assertEqual(len(context.responses), 1)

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

    def test_decimal_structured_results_preserve_exact_tokens_in_json_and_sse(self):
        values = (
            '{"results":[{"similarity":1.234567890123456789,"exponent":1E+02,"zero":-0.0,"tiny":1e-9999,"literal":"1.2"}]}',
            '[0.875,{"score":1.2500},"quoted \\"value\\"",true,null]',
            "-0.0",
            "1.5",
        )
        for transport in ("application/json", "text/event-stream"):
            for raw_value in values:
                with (
                    self.subTest(transport=transport, value=raw_value),
                    self._structured_response(raw_value, transport=transport) as (context, _),
                ):
                    result = self.handlers["mcp.tool.invoke"](request(), context)
                    self.assertEqual(result["status"], "succeeded")
                    self.assertEqual(
                        result["result_text"],
                        "Synthetic text\n\nMCP structured content (JSON):\n" + raw_value,
                    )
                    self.assertNotIn("result_canonical_json", result)
                    validate_mcp_tool_invoke_response_for_request(result, request())

    def test_canonical_structured_results_keep_existing_bytes_for_all_json_roots(self):
        for value in ({"z": "\n\x00é", "a": 1}, [1, True, None, "text"], "text", 1, True, None):
            with (
                self.subTest(value=value),
                self._structured_response(json.dumps(value, ensure_ascii=False)) as (context, _),
            ):
                result = self.handlers["mcp.tool.invoke"](request(), context)
                expected = McpToolInvokeResponse.from_result(
                    request(), result_text="Synthetic text", result_json_value=value
                ).payload
                self.assertEqual(result, expected)

    def test_decimal_text_keeps_structured_limits_and_rejects_invalid_wire_values(self):
        valid_depth = "[" * 15 + "0.5" + "]" * 15
        with self._structured_response(valid_depth) as (context, _):
            result = self.handlers["mcp.tool.invoke"](request(), context)
        self.assertTrue(result["result_text"].endswith(valid_depth))
        invalid_values = (
            '{"n":1e309}',
            '{"n":NaN}',
            '{"n":Infinity}',
            '{"n":-Infinity}',
            '{"n":0.5,"n":1}',
            '{"n":0.5,"bad":-0}',
            '{"n":0.5,"bad":9223372036854775808}',
            '{"n":0.5,"bad":"\\ud800"}',
            "[" * 16 + "0.5" + "]" * 16,
            "[" + ",".join(["0.5"] * 257) + "]",
            "[" + ",".join("[" + ",".join(["0.5"] * 256) + "]" for _ in range(16)) + "]",
            '{"n":0.5,}',
        )
        for raw_value in invalid_values:
            with (
                self.subTest(value=raw_value[:80]),
                self._structured_response(raw_value) as (context, _),
                self.assertRaisesRegex(RuntimeError, "^mcp_outcome_unknown$"),
            ):
                self.handlers["mcp.tool.invoke"](request(), context)

    def test_decimal_text_aggregate_utf8_limit_includes_label_and_existing_text(self):
        prefix = "Synthetic text\n\nMCP structured content (JSON):\n"
        fixed = '{"n":0.5,"text":""}'
        available = 65_536 - len((prefix + fixed).encode())
        payload_text = "é" * (available // 2) + "x" * (available % 2)
        raw_value = '{"n":0.5,"text":' + json.dumps(payload_text, ensure_ascii=False) + "}"
        with self._structured_response(raw_value) as (context, _):
            result = self.handlers["mcp.tool.invoke"](request(), context)
        self.assertEqual(len(result["result_text"].encode()), 65_536)
        with (
            self._structured_response(raw_value[:-2] + 'x"}') as (context, _),
            self.assertRaisesRegex(RuntimeError, "^mcp_outcome_unknown$"),
        ):
            self.handlers["mcp.tool.invoke"](request(), context)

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
