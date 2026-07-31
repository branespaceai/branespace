from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from branespace.app.services.models.inference import (
    invoke_model_inference_with_trace,
)
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.connections.fixtures import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
)
from tests.support.models.openai_runtime import (
    OPENAI_CALLER_PLUGIN_ID,
    OPENAI_PROVIDER_ID,
    ClosableHTTPResponse,
    RaisingOpenAIOpener,
    RecordingOpenAIHTTP,
    RecordingOpenAIOpener,
    RecordingReadableVault,
    RedirectResponse,
    SizedHTTPResponse,
    StaticOpenAIOpener,
    TrackingHTTPError,
    activate_openai_caller_fixture,
    assert_authorization_header_matches,
    assert_vault_read_refs,
    build_process_global_urlopen_opener,
    create_openai_connection_and_default,
    grant_openai_model_infer,
    load_openai_provider_module,
    model_request,
    write_openai_caller_fixture,
)


class OpenAIProviderRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._original_build_opener = urllib.request.build_opener
        urllib.request.build_opener = build_process_global_urlopen_opener

    def tearDown(self) -> None:
        urllib.request.build_opener = self._original_build_opener

    def test_openai_manifest_declares_only_runtime_supported_connection_settings(self) -> None:
        manifest_path = PLUGIN_SOURCE_ROOTS[0] / "provider.openai" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], "0.1.5")
        self.assertEqual(len(manifest["connection_types"]), 1)
        self.assertEqual(
            manifest["connection_types"][0]["settings_schema"],
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"organization_id": {"type": "string"}},
                "required": [],
            },
        )

    def test_openai_runtime_registers_model_provider_handler_and_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
        provider = next(
            descriptor
            for descriptor in runtime.active_capabilities.descriptors()
            if descriptor.provider_id == OPENAI_PROVIDER_ID
        )
        handler = next(
            handler
            for handler in runtime.provider_handlers
            if handler.provider_id == OPENAI_PROVIDER_ID
        )
        authority = next(
            authority
            for authority in runtime.model_inference_authorities
            if authority.provider_id == OPENAI_PROVIDER_ID
        )
        sidecar = next(
            sidecar
            for sidecar in runtime.provider_contract_sidecars
            if sidecar.provider_id == OPENAI_PROVIDER_ID
        )
        runtime_identity = next(
            identity
            for identity in runtime.activated_manifest_digests
            if identity.plugin_id == OPENAI_PLUGIN_ID
        )
        self.assertEqual(provider.provider_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(provider.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertIs(provider.risk_class, RiskClass.HIGH)
        self.assertTrue(handler.accepts_context)
        self.assertEqual(authority.provider_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(authority.provider_class, "cloud_api")
        self.assertEqual(authority.data_egress_class, "external_provider")
        self.assertEqual(authority.connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(sidecar.provider_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(sidecar.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertEqual(sidecar.steward_plugin_id, "ai.branespace.core.models")
        self.assertEqual(sidecar.contract_id, "model.infer.v1")
        self.assertEqual(
            sidecar.contract_digest,
            "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        )
        self.assertEqual(sidecar.activated_manifest_digest, runtime_identity.manifest_digest)
        self.assertEqual(
            sidecar.runtime_artifact_revision,
            runtime_identity.runtime_artifact_revision,
        )

    def test_openai_runtime_invokes_responses_api_and_returns_model_response(self) -> None:
        fake_http = RecordingOpenAIHTTP(
            {
                "id": "resp_test",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "OpenAI translated response.",
                                "annotations": [],
                            }
                        ],
                    }
                ],
            }
        )
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                app_home = initialized_home(root)
                caller_plugin_source_root = root / "plugins"
                plugin_source_roots = (caller_plugin_source_root, *PLUGIN_SOURCE_ROOTS)
                activate_openai_plugin(app_home)
                write_openai_caller_fixture(caller_plugin_source_root)
                activate_openai_caller_fixture(app_home, plugin_source_roots)
                create_openai_connection_and_default(
                    app_home,
                    settings={"organization_id": "org_integration"},
                )
                grant_openai_model_infer(app_home, model_id="gpt-5.5")
                vault = RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"})
                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("Hello OpenAI", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=plugin_source_roots,
                    vault=vault,
                )
        finally:
            urllib.request.urlopen = original_urlopen
        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data,
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "OpenAI translated response."}],
                "stop_reason": "complete",
                "usage": {},
                "provider_trace": {
                    "provider_id": OPENAI_PROVIDER_ID,
                    "provider_plugin_id": OPENAI_PLUGIN_ID,
                    "request_schema": "model.infer.request.v1",
                    "response_schema": "model.infer.response.v1",
                },
            },
        )
        assert_vault_read_refs(self, vault=vault, expected_ref="env:OPENAI_API_KEY")
        self.assertEqual(len(fake_http.calls), 1)
        call = fake_http.calls[0]
        self.assertEqual(call["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(call["timeout"], 30)
        self.assertEqual(call["headers"]["content-type"], "application/json")
        assert_authorization_header_matches(
            self,
            header=call["headers"]["authorization"],
            secret_value="sk-test-openai-key",
        )
        self.assertEqual(call["headers"]["openai-organization"], "org_integration")
        self.assertEqual(call["body"]["model"], "gpt-5.5")
        self.assertEqual(call["body"]["input"], "Hello OpenAI")
        self.assertEqual(call["body"]["max_output_tokens"], 64)

    def test_openai_http_uses_redirect_rejecting_opener_and_organization_header(self) -> None:
        provider = load_openai_provider_module()
        fake_http = RecordingOpenAIHTTP(
            {
                "status": "completed",
                "output": [{"content": [{"type": "output_text", "text": "provider response"}]}],
            }
        )
        captured_handlers: list[object] = []
        original_build_opener = urllib.request.build_opener
        original_urlopen = urllib.request.urlopen

        def build_redirect_rejecting_opener(*handlers):
            captured_handlers.extend(handlers)
            return RecordingOpenAIOpener(fake_http)

        def reject_process_global_urlopen(*args, **kwargs):
            raise AssertionError("OpenAI must use its redirect-rejecting opener")

        urllib.request.build_opener = build_redirect_rejecting_opener
        urllib.request.urlopen = reject_process_global_urlopen
        try:
            response = provider._post_openai_json(
                url="https://api.openai.com/v1/responses",
                payload={"model": "gpt-5.5", "input": "Hello OpenAI"},
                api_key="sk-test-openai-key",
                organization_id="org_test",
                timeout=30,
            )
        finally:
            urllib.request.build_opener = original_build_opener
            urllib.request.urlopen = original_urlopen

        self.assertEqual(response["status"], "completed")
        self.assertEqual(
            len(
                [
                    handler
                    for handler in captured_handlers
                    if isinstance(handler, provider._RejectOpenAIRedirects)
                ]
            ),
            1,
        )
        self.assertEqual(len(fake_http.calls), 1)
        self.assertEqual(fake_http.calls[0]["headers"]["openai-organization"], "org_test")

    def test_openai_redirect_handler_rejects_every_redirect_without_second_request(self) -> None:
        provider = load_openai_provider_module()

        for status_code in (301, 302, 303, 307, 308):
            response = RedirectResponse()
            with (
                self.subTest(status_code=status_code),
                self.assertRaisesRegex(
                    provider.OpenAIProviderRuntimeError,
                    "provider HTTP failure",
                ),
            ):
                provider._RejectOpenAIRedirects().redirect_request(
                    None,
                    response,
                    status_code,
                    "redirect",
                    {},
                    "https://attacker.invalid/collect",
                )
            self.assertTrue(response.closed)

    def test_openai_response_body_limit_is_independent_of_content_length(self) -> None:
        provider = load_openai_provider_module()
        exact = SizedHTTPResponse(b"x" * 8, headers={"Content-Length": "8"})
        absent_length = SizedHTTPResponse(b"x" * 8, headers={})
        oversized = SizedHTTPResponse(b"x" * 9, headers={"Content-Length": "1"})
        chunked_oversized = SizedHTTPResponse(
            b"x" * 9,
            headers={"Transfer-Encoding": "chunked"},
        )

        self.assertEqual(provider._read_openai_response_body(exact, max_bytes=8), b"x" * 8)
        self.assertEqual(provider._read_openai_response_body(absent_length, max_bytes=8), b"x" * 8)
        for response in (oversized, chunked_oversized):
            with self.assertRaisesRegex(
                provider.OpenAIProviderRuntimeError,
                "provider response exceeded size limit",
            ):
                provider._read_openai_response_body(response, max_bytes=8)

        self.assertEqual(exact.read_amounts, [9])
        self.assertEqual(absent_length.read_amounts, [9])
        self.assertEqual(oversized.read_amounts, [9])
        self.assertEqual(chunked_oversized.read_amounts, [9])

    def test_openai_post_closes_normal_oversized_and_http_error_responses(self) -> None:
        provider = load_openai_provider_module()
        normal = ClosableHTTPResponse(b"{}")
        oversized = ClosableHTTPResponse(b"x" * 9)
        http_errors = [TrackingHTTPError() for _ in range(3)]
        original_build_opener = urllib.request.build_opener
        original_limit = provider.OPENAI_MAX_RESPONSE_BYTES
        try:
            provider.OPENAI_MAX_RESPONSE_BYTES = 8
            urllib.request.build_opener = lambda *handlers: StaticOpenAIOpener(normal)
            self.assertEqual(
                provider._post_openai_json(
                    url="https://api.openai.com/v1/responses",
                    payload={"model": "gpt-5.5", "input": "Hello OpenAI"},
                    api_key="sk-test-openai-key",
                    organization_id=None,
                    timeout=30,
                ),
                {},
            )

            urllib.request.build_opener = lambda *handlers: StaticOpenAIOpener(oversized)
            with self.assertRaisesRegex(
                provider.OpenAIProviderRuntimeError,
                "provider response exceeded size limit",
            ):
                provider._post_openai_json(
                    url="https://api.openai.com/v1/responses",
                    payload={"model": "gpt-5.5", "input": "Hello OpenAI"},
                    api_key="sk-test-openai-key",
                    organization_id=None,
                    timeout=30,
                )

            for http_error in http_errors:
                urllib.request.build_opener = lambda *handlers, error=http_error: (
                    RaisingOpenAIOpener(error)
                )
                with self.assertRaisesRegex(
                    provider.OpenAIProviderRuntimeError,
                    "provider HTTP failure",
                ):
                    provider._post_openai_json(
                        url="https://api.openai.com/v1/responses",
                        payload={"model": "gpt-5.5", "input": "Hello OpenAI"},
                        api_key="sk-test-openai-key",
                        organization_id=None,
                        timeout=30,
                    )
        finally:
            provider.OPENAI_MAX_RESPONSE_BYTES = original_limit
            urllib.request.build_opener = original_build_opener

        self.assertTrue(normal.closed)
        self.assertTrue(oversized.closed)
        self.assertTrue(all(http_error.was_closed for http_error in http_errors))

    def test_openai_response_mapping_requires_successful_terminal_status(self) -> None:
        provider = load_openai_provider_module()
        output = [{"content": [{"type": "output_text", "text": "bounded partial response"}]}]

        max_tokens = provider._model_response_from_openai_response(
            {
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "output": output,
            }
        )
        content_filter = provider._model_response_from_openai_response(
            {
                "status": "incomplete",
                "incomplete_details": {"reason": "content_filter"},
                "output": output,
            }
        )

        self.assertEqual(max_tokens["stop_reason"], "max_output_tokens")
        self.assertEqual(content_filter["stop_reason"], "provider_stopped")
        for status in (None, "queued", "in_progress", "failed", "cancelled"):
            with (
                self.subTest(status=status),
                self.assertRaisesRegex(
                    provider.OpenAIProviderRuntimeError,
                    "provider response status was not successful",
                ),
            ):
                provider._model_response_from_openai_response({"status": status, "output": output})
        for incomplete_details in (None, {}, {"reason": "unknown"}):
            with (
                self.subTest(incomplete_details=incomplete_details),
                self.assertRaisesRegex(
                    provider.OpenAIProviderRuntimeError,
                    "provider response status was not successful",
                ),
            ):
                provider._model_response_from_openai_response(
                    {
                        "status": "incomplete",
                        "incomplete_details": incomplete_details,
                        "output": output,
                    }
                )

    def test_openai_organization_id_rejects_header_injection_and_padding(self) -> None:
        provider = load_openai_provider_module()

        self.assertIsNone(provider._openai_organization_id({}))
        self.assertEqual(
            provider._openai_organization_id({"organization_id": "org_test-123"}),
            "org_test-123",
        )
        for invalid in ("", " org_test", "org_test ", "org\r\nInjected: yes", 3):
            with (
                self.subTest(invalid=invalid),
                self.assertRaisesRegex(
                    provider.OpenAIProviderRuntimeError,
                    "invalid OpenAI organization id",
                ),
            ):
                provider._openai_organization_id({"organization_id": invalid})


if __name__ == "__main__":
    unittest.main()
