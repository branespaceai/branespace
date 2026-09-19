"""Real staged gateway plus Core custody, with synthetic dispatch/recipient authority.

The socket is pinned to the disposable test server. No user credential, live
recipient acceptance, or production vault/authorization eligibility is claimed.
"""

from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.secrets.mcp_bearer_response import McpBearerResponseCustody
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.credential_response_policy import (
    CredentialReflectionBlocked,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.plugin_api.contracts.mcp_catalog_read_v1 import McpCatalogReadRequest
from tests.contract.tools.remote.test_mcp_contracts import request
from tests.support.extensions.mcp_gateway import Context, fault_server, load_gateway, reply, tool
from tests.support.secrets.recording_vault import RecordingReadWriteVault

TOKEN = "fictional-exact-mcp-vault-credential"
DIGEST = "sha256:" + "1" * 64


class _HostContext(Context):
    def __init__(self, *, catalog=False):
        super().__init__(
            "static_bearer",
            commitment=McpCatalogReadRequest({"schema_version": 1}).digest if catalog else None,
        )
        self.vault = RecordingReadWriteVault()
        self.ref = SecretRef("os", "disposable.mcp.bearer_token")
        self.vault.store_secret(self.ref, SecretValue(TOKEN))
        self.invalidated, self.raw_handle = False, None
        self.custody = McpBearerResponseCustody(
            operation_id="7db2d3e4-aaaa-4abc-9def-123456789012",
            source_binding_digest=DIGEST,
            recipient_acceptance_digest=DIGEST,
            dispatch_fence_digest=DIGEST,
            normalized_limit=524_288 if catalog else 131_072,
            require_current=self.current,
            read_bearer=lambda: self.vault.read_secret(self.ref),
            invalidate_recipient=self.invalidate,
        )

    def current(self):
        if not self.marked or self.invalidated:
            raise ValueError

    def invalidate(self):
        self.invalidated = True

    def require_secret(self, name):
        self.calls.append("secret")
        return self.custody.release_static_bearer(name)

    def admit_bearer_response(self, raw):
        self.calls.append("admit")
        self.raw_handle = self.custody.admit_raw(raw)
        return self.raw_handle

    def finish(self, response):
        return self.custody.admit_normalized(
            canonical_json_bytes(response), raw_admission=self.raw_handle
        )


class McpBearerCustodyGatewayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.runtime, cls.handlers = load_gateway(Path(cls.temp.name))
        cls.gateway = cls.handlers["mcp.tool.invoke"].__wrapped__.__globals__
        cls.http, cls.wire = cls.gateway["http"], cls.gateway["wire"]

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def context(self, *, catalog=False):
        context = _HostContext(catalog=catalog)
        self.addCleanup(context.custody.close)
        return context

    def test_real_staged_catalog_pages_and_invoke_join_both_host_admissions_with_one_vault_read(
        self,
    ):
        def behavior(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
            if body["method"] == "tools/list":
                if "cursor" not in body["params"]:
                    return reply(body, {"tools": [tool()], "nextCursor": "next"})
                return reply(body, {"tools": [tool("second")]})
            return reply(body, {"content": [{"type": "text", "text": "safe response"}]})

        with fault_server(self.http, behavior) as seen:
            for catalog in (True, False):
                context = self.context(catalog=catalog)
                response = self.handlers["mcp.catalog.read" if catalog else "mcp.tool.invoke"](
                    {"schema_version": 1} if catalog else request(), context
                )
                self.assertEqual(response["status"], "succeeded")
                self.assertRegex(context.finish(response), r"^sha256:[0-9a-f]{64}$")
                self.assertEqual(context.vault.read_refs, [str(context.ref)])
                self.assertEqual(
                    context.calls, (["schema"] if not catalog else []) + ["mark", "secret", "admit"]
                )
                self.assertFalse(context.invalidated)
                self.assertIsNone(context.custody._private)
            self.assertEqual(len(seen), 3)

    def test_reflected_http_header_blocks_tool_material_and_preserves_possible_effect(self):
        for value in (TOKEN, base64.b64encode(TOKEN.encode()).decode()):
            context = self.context()

            def behavior(body, _, value=value):
                status, kind, content, _ = reply(
                    body, {"content": [{"type": "text", "text": "safe"}]}
                )
                return status, kind, content, [("X-Fixture", value)]

            with fault_server(self.http, behavior) as seen:
                with self.assertRaisesRegex(
                    self.gateway["McpOutcomeUnknown"], "^mcp_outcome_unknown$"
                ):
                    self.handlers["mcp.tool.invoke"](request(), context)
                self.assertEqual(len(seen), 1)
            self.assertTrue(context.invalidated)
            self.assertTrue(context.custody.reflection_blocked)
            self.assertIsNone(context.raw_handle)
            self.assertIsNone(context.custody._private)

    def test_catalog_reflection_returns_only_sanitized_failure_and_no_catalog(self):
        context = self.context(catalog=True)

        def behavior(body, _):
            return reply(body, {"tools": [tool() | {"description": TOKEN}]})

        with fault_server(self.http, behavior) as seen:
            response = self.handlers["mcp.catalog.read"]({"schema_version": 1}, context)
            self.assertEqual(len(seen), 1)
        self.assertEqual(
            response, {"schema_version": 1, "status": "failed", "failure_code": "catalog_invalid"}
        )
        self.assertTrue(context.invalidated)
        self.assertTrue(context.custody.reflection_blocked)
        self.assertIsNone(context.raw_handle)

    def test_safe_raw_response_does_not_authorize_a_reflected_normalized_provider_result(self):
        context = self.context()
        normalize = self.wire.invocation_result

        def reflect(result, sent):
            return dict(normalize(result, sent), result_text=TOKEN)

        with (
            fault_server(
                self.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": "safe"}]}),
            ) as seen,
            patch.object(self.wire, "invocation_result", reflect),
        ):
            response = self.handlers["mcp.tool.invoke"](request(), context)
            self.assertEqual(response["status"], "succeeded")
            self.assertIsNotNone(context.raw_handle)
            with self.assertRaises(CredentialReflectionBlocked):
                context.finish(response)
            self.assertEqual(len(seen), 1)
        self.assertTrue(context.invalidated)
        self.assertIsNone(context.custody._private)

    def test_rejected_http_headers_or_malformed_mcp_still_reach_the_host_reflection_fence(self):
        for catalog in (False, True):
            for failure in ("malformed_json", "duplicate_header", "unauthorized"):
                with self.subTest(catalog=catalog, failure=failure):
                    context = self.context(catalog=catalog)

                    def behavior(body, _, failure=failure):
                        if failure == "malformed_json":
                            return 200, "application/json", b'{"reflected":"' + TOKEN.encode(), []
                        headers = [("X-Fixture", TOKEN)]
                        if failure == "duplicate_header":
                            headers.append(("X-Fixture", "duplicate"))
                        return (
                            (401 if failure == "unauthorized" else 200),
                            "application/json",
                            b"{}",
                            headers,
                        )

                    with fault_server(self.http, behavior) as seen:
                        if catalog:
                            response = self.handlers["mcp.catalog.read"](
                                {"schema_version": 1}, context
                            )
                            self.assertEqual(response["status"], "failed")
                            self.assertNotIn(TOKEN, repr(response))
                        else:
                            with self.assertRaisesRegex(
                                self.gateway["McpOutcomeUnknown"], "^mcp_outcome_unknown$"
                            ):
                                self.handlers["mcp.tool.invoke"](request(), context)
                        self.assertEqual(len(seen), 1)
                    self.assertTrue(context.invalidated)
                    self.assertTrue(context.custody.reflection_blocked)
                    self.assertEqual(context.calls.count("admit"), 1)
                    self.assertIsNone(context.raw_handle)
