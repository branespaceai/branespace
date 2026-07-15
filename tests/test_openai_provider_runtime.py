from __future__ import annotations

import http.client
import importlib.util
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from typing import Any

from branespace.app.services.connections import (
    create_connection,
    onboard_connection,
    set_global_default_connection,
)
from branespace.app.services.model_inference import (
    grant_model_inference_authority,
    invoke_local_model_inference,
    invoke_model_inference_with_trace,
)
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.app.services.plugins.commands import activate_plugin, enable_plugin, install_plugin
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import SQLiteScopedPermissionGrantStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.test_capability_admission_inspection import write_manifest
from tests.test_connection_commands import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
)
from tests.test_local_model_caller_plugin import LOCAL_MODEL_CALLER_PLUGIN_ID

OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_CALLER_PLUGIN_ID = "ai.branespace.fixture.openai_caller"
OPENAI_PROVIDER_MODULE_PATH = PLUGIN_SOURCE_ROOTS[0] / "provider.openai" / "openai_provider.py"


class OpenAIProviderRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._original_build_opener = urllib.request.build_opener
        urllib.request.build_opener = build_process_global_urlopen_opener

    def tearDown(self) -> None:
        urllib.request.build_opener = self._original_build_opener

    def test_openai_manifest_declares_only_runtime_supported_connection_settings(self) -> None:
        manifest_path = PLUGIN_SOURCE_ROOTS[0] / "provider.openai" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(manifest["version"], "0.1.3")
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

        self.assertEqual(
            provider._read_openai_response_body(exact, max_bytes=8),
            b"x" * 8,
        )
        self.assertEqual(
            provider._read_openai_response_body(absent_length, max_bytes=8),
            b"x" * 8,
        )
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

    def test_local_model_caller_openai_smoke_path_uses_connections_authority_and_events(
        self,
    ) -> None:
        fake_http = RecordingOpenAIHTTP(
            {
                "id": "resp_smoke",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "OpenAI smoke response.",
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
                vault = RecordingReadWriteVault()
                activate_openai_plugin(app_home)
                activate_local_model_caller(app_home)

                onboarded = onboard_connection(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    display_name="OpenAI smoke",
                    settings={},
                    secret_values={"api_key": "sk-test-openai-key"},
                    explicit_secret_refs={},
                    set_default=True,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="test-user",
                    vault=vault,
                )
                authority = grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OPENAI_PROVIDER_ID,
                    model_id="gpt-5.5",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    actor_id="test-user",
                )

                result = invoke_local_model_inference(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OPENAI_PROVIDER_ID,
                    model_id="gpt-5.5",
                    input_text="Hello OpenAI smoke path",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=vault,
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.urlopen = original_urlopen

        generated_ref = f"os:{onboarded.connection_id}.api_key"
        self.assertEqual(onboarded.connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(onboarded.declaring_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(onboarded.secret_refs, {"api_key": generated_ref})
        self.assertTrue(onboarded.default_set)
        self.assertEqual(vault.store_calls, [("store", generated_ref, "sk-test-openai-key")])

        self.assertEqual(authority.status, "active")
        self.assertEqual(authority.caller_plugin_id, LOCAL_MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(authority.provider_id, OPENAI_PROVIDER_ID)
        self.assertEqual(authority.provider_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(authority.model_id, "gpt-5.5")

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(result.caller_plugin_id, LOCAL_MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(result.requested_provider_id, OPENAI_PROVIDER_ID)
        self.assertEqual(result.selected_provider_id, OPENAI_PROVIDER_ID)
        self.assertEqual(result.selected_provider_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(result.selected_model_id, "gpt-5.5")
        self.assertEqual(result.text_outputs, ("OpenAI smoke response.",))
        self.assertEqual(vault.read_refs, [generated_ref])

        self.assertEqual(len(fake_http.calls), 1)
        call = fake_http.calls[0]
        self.assertEqual(call["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(call["body"]["model"], "gpt-5.5")
        self.assertEqual(call["body"]["input"], "Hello OpenAI smoke path")
        self.assertNotIn("max_output_tokens", call["body"])
        assert_authorization_header_matches(
            self,
            header=call["headers"]["authorization"],
            secret_value="sk-test-openai-key",
        )

        self.assertEqual(
            [event.event_type for event in events],
            [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE],
        )
        for event in events:
            event_text = str(event.payload)
            self.assertFalse(event.payload["payload_persisted"])
            self.assertFalse(event.payload["response_data_persisted"])
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="Hello OpenAI smoke path",
                label="prompt text in smoke invocation event",
            )
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="OpenAI smoke response.",
                label="provider output in smoke invocation event",
            )
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="sk-test-openai-key",
                label="secret value in smoke invocation event",
            )
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden=generated_ref,
                label="secret ref in smoke invocation event",
            )

    def test_openai_runtime_records_started_before_http_and_completed_after_success(self) -> None:
        observed_started_before_http: list[bool] = []
        current_app_home: Path | None = None

        class EventCheckingHTTP(RecordingOpenAIHTTP):
            def __call__(self, request, *, timeout: int):
                if current_app_home is None:
                    raise AssertionError("app home must be set before provider HTTP call")
                events = model_invocation_events(current_app_home)
                observed_started_before_http.append(
                    any(event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE for event in events)
                )
                return super().__call__(request, timeout=timeout)

        fake_http = EventCheckingHTTP(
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
                                "text": "event checked",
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
                current_app_home = app_home
                caller_plugin_source_root = root / "plugins"
                plugin_source_roots = (caller_plugin_source_root, *PLUGIN_SOURCE_ROOTS)
                activate_openai_plugin(app_home)
                write_openai_caller_fixture(caller_plugin_source_root)
                activate_openai_caller_fixture(app_home, plugin_source_roots)
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("do not persist this prompt", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=plugin_source_roots,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "succeeded")
        self.assertEqual(observed_started_before_http, [True])
        self.assertEqual(
            [event.event_type for event in events],
            [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE],
        )
        for event in events:
            event_text = str(event.payload)
            self.assertFalse(event.payload["payload_persisted"])
            self.assertFalse(event.payload["response_data_persisted"])
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="do not persist this prompt",
                label="prompt text in model invocation event",
            )
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="event checked",
                label="provider output in model invocation event",
            )
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="OPENAI_API_KEY",
                label="secret ref in model invocation event",
            )
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="sk-test-openai-key",
                label="secret value in model invocation event",
            )
            self.assertEqual(event.payload["selected_provider_id"], OPENAI_PROVIDER_ID)
            self.assertEqual(event.payload["selected_provider_plugin_id"], OPENAI_PLUGIN_ID)
            self.assertEqual(event.payload["selected_model_id"], "gpt-5.5")

    def test_openai_runtime_rejects_empty_provider_output_text(self) -> None:
        fake_http = RecordingOpenAIHTTP(
            {
                "id": "resp_empty",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "",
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
                create_openai_connection_and_default(app_home)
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
        self.assertEqual(invocation.invocation_state, "provider_failed")
        self.assertIsNone(invocation.response_envelope)
        assert_vault_read_refs(self, vault=vault, expected_ref="env:OPENAI_API_KEY")
        self.assertEqual(len(fake_http.calls), 1)

    def test_openai_runtime_sanitizes_http_protocol_read_failures(self) -> None:
        fake_http = RecordingOpenAIHTTPReadFailure(
            http.client.IncompleteRead(b"partial-secret-provider-body", 42)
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
                create_openai_connection_and_default(app_home)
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
        self.assertEqual(invocation.invocation_state, "provider_failed")
        self.assertIsNone(invocation.response_envelope)
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=invocation,
            forbidden="partial-secret-provider-body",
            label="provider body marker",
        )
        assert_vault_read_refs(self, vault=vault, expected_ref="env:OPENAI_API_KEY")
        self.assertEqual(len(fake_http.calls), 1)

    def test_openai_http_protocol_failures_raise_sanitized_runtime_error(self) -> None:
        provider = load_openai_provider_module()
        fake_http = RecordingOpenAIHTTPReadFailure(
            http.client.IncompleteRead(b"partial-secret-provider-body", 42)
        )
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with self.assertRaises(provider.OpenAIProviderRuntimeError) as raised:
                provider._post_openai_json(
                    url="https://api.openai.com/v1/responses",
                    payload={"model": "gpt-5.5", "input": "Hello OpenAI"},
                    api_key="sk-test-openai-key",
                    organization_id=None,
                    timeout=30,
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(str(raised.exception), "provider network failure")
        assert_text_does_not_contain(
            self,
            text=str(raised.exception),
            forbidden="partial-secret-provider-body",
            label="provider body marker",
        )
        self.assertEqual(len(fake_http.calls), 1)

    def test_openai_runtime_missing_default_connection_fails_without_http(self) -> None:
        fake_http = RecordingOpenAIHTTP({"output": []})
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
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("no connection", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=plugin_source_roots,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(fake_http.calls, [])
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="OPENAI_API_KEY",
            label="secret ref",
        )
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="sk-test-openai-key",
            label="secret value",
        )

    def test_openai_runtime_missing_secret_fails_without_http(self) -> None:
        fake_http = RecordingOpenAIHTTP({"output": []})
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
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("no secret", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=plugin_source_roots,
                    vault=RecordingReadableVault({}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(fake_http.calls, [])
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="OPENAI_API_KEY",
            label="secret ref",
        )

    def test_openai_runtime_http_failure_is_sanitized(self) -> None:
        fake_http = RaisingHTTP(urllib.error.URLError("leaked sk-test-openai-key prompt text"))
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
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("secret prompt text", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=plugin_source_roots,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(fake_http.calls, 1)
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="sk-test-openai-key",
            label="secret value",
        )
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="secret prompt text",
            label="prompt text",
        )

    def test_openai_runtime_records_failed_terminal_event_for_provider_failure(self) -> None:
        fake_http = RaisingHTTP(urllib.error.URLError("leaked prompt and sk-test-openai-key"))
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
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("failed prompt", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=plugin_source_roots,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(
            [event.event_type for event in events],
            [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_FAILED_EVENT_TYPE],
        )
        failed_payload_text = str(events[-1].payload)
        assert_text_does_not_contain(
            self,
            text=failed_payload_text,
            forbidden="failed prompt",
            label="prompt text in failed model invocation event",
        )
        assert_text_does_not_contain(
            self,
            text=failed_payload_text,
            forbidden="leaked prompt",
            label="provider error text in failed model invocation event",
        )
        assert_text_does_not_contain(
            self,
            text=failed_payload_text,
            forbidden="OPENAI_API_KEY",
            label="secret ref in failed model invocation event",
        )
        assert_text_does_not_contain(
            self,
            text=failed_payload_text,
            forbidden="sk-test-openai-key",
            label="secret value in failed model invocation event",
        )

    def test_openai_runtime_invalid_provider_json_is_sanitized(self) -> None:
        fake_http = InvalidJSONHTTP()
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
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("invalid json", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=plugin_source_roots,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(fake_http.calls, 1)
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="invalid json",
            label="prompt text",
        )
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="OPENAI_API_KEY",
            label="secret ref",
        )
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="sk-test-openai-key",
            label="secret value",
        )

    def test_openai_runtime_provider_response_without_text_is_sanitized(self) -> None:
        fake_http = RecordingOpenAIHTTP({"id": "resp_empty", "status": "completed", "output": []})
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
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("empty output", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=plugin_source_roots,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(len(fake_http.calls), 1)
        self.assertIsNone(traced.invocation_result.response_envelope)
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="empty output",
            label="prompt text",
        )
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="OPENAI_API_KEY",
            label="secret ref",
        )
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="sk-test-openai-key",
            label="secret value",
        )

    def test_openai_runtime_rejects_provider_output_that_contains_revealed_secret(self) -> None:
        fake_http = RecordingOpenAIHTTP(
            {
                "id": "resp_secret",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "leaked sk-test-openai-key",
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
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("secret leak", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=plugin_source_roots,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "response_invalid")
        self.assertIsNone(traced.invocation_result.response_envelope)
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=traced.invocation_result,
            forbidden="sk-test-openai-key",
            label="secret value",
        )


def model_request(text: str = "hello openai", *, model_id: str = "gpt-5.5") -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text}],
        "generation": {"max_output_tokens": 64},
        "model": {"requested_model_id": model_id},
        "metadata": {},
    }


def model_invocation_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type.startswith("kernel.model.invocation.")
        )


def assert_text_does_not_contain(
    testcase: unittest.TestCase,
    *,
    text: str | None,
    forbidden: str,
    label: str,
) -> None:
    testcase.assertFalse(forbidden in (text or ""), f"unexpected {label} leakage")


def assert_invocation_result_does_not_contain(
    testcase: unittest.TestCase,
    *,
    invocation_result: Any,
    forbidden: str,
    label: str,
) -> None:
    assert_text_does_not_contain(
        testcase,
        text=invocation_result.invocation_reason,
        forbidden=forbidden,
        label=f"{label} in invocation reason",
    )
    assert_text_does_not_contain(
        testcase,
        text=invocation_result.provider_error_reason,
        forbidden=forbidden,
        label=f"{label} in provider error reason",
    )


def assert_authorization_header_matches(
    testcase: unittest.TestCase,
    *,
    header: object,
    secret_value: str,
) -> None:
    testcase.assertTrue(isinstance(header, str), "authorization header must be a string")
    if not isinstance(header, str):
        return
    testcase.assertTrue(header == f"Bearer {secret_value}", "authorization header mismatch")


def assert_vault_read_refs(
    testcase: unittest.TestCase,
    *,
    vault: RecordingReadableVault,
    expected_ref: str,
) -> None:
    testcase.assertTrue(vault.read_refs == [expected_ref], "vault secret read refs mismatch")


def create_openai_connection_and_default(
    app_home: Path,
    *,
    settings: dict[str, object] | None = None,
) -> None:
    created = create_connection(
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        display_name="OpenAI default",
        settings={} if settings is None else settings,
        secret_refs={"api_key": "env:OPENAI_API_KEY"},
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    set_global_default_connection(
        home=app_home,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        connection_id=created.connection_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def activate_local_model_caller(app_home: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def activate_openai_caller_fixture(
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=OPENAI_CALLER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=OPENAI_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=OPENAI_CALLER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def grant_openai_model_infer(app_home: Path, *, model_id: str = "gpt-5.5") -> None:
    scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=OPENAI_PROVIDER_ID,
        provider_plugin_id=OPENAI_PLUGIN_ID,
        provider_class="cloud_api",
        model_id=model_id,
        data_egress_class="external_provider",
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
    )
    with closing(connect_database(database_path(app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id="test-user",
        )


def write_openai_caller_fixture(source_root: Path) -> Path:
    module_name = OPENAI_CALLER_PLUGIN_ID.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    write_manifest(
        plugin_dir,
        plugin_id=OPENAI_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[MODEL_INFER_CAPABILITY_NAME],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def load_openai_provider_module():
    spec = importlib.util.spec_from_file_location(
        "test_openai_provider_runtime_openai_provider",
        OPENAI_PROVIDER_MODULE_PATH,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("OpenAI provider module spec is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RecordingReadWriteVault:
    def __init__(self) -> None:
        self._values: dict[str, str] = {}
        self.store_calls: list[tuple[str, str, str]] = []
        self.update_calls: list[tuple[str, str, str]] = []
        self.delete_calls: list[tuple[str, str]] = []
        self.read_refs: list[str] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_refs.append(str(secret_ref))
        try:
            return SecretValue(self._values[str(secret_ref)])
        except KeyError:
            raise SecretNotFound("secret ref is not configured") from None

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        ref = str(secret_ref)
        value = secret_value.reveal()
        self._values[ref] = value
        self.store_calls.append(("store", ref, value))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        ref = str(secret_ref)
        value = secret_value.reveal()
        self._values[ref] = value
        self.update_calls.append(("update", ref, value))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        ref = str(secret_ref)
        self._values.pop(ref, None)
        self.delete_calls.append(("delete", ref))


class RecordingReadableVault:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = dict(values)
        self.read_refs: list[str] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_refs.append(str(secret_ref))
        try:
            return SecretValue(self._values[str(secret_ref)])
        except KeyError:
            raise SecretNotFound("secret ref is not configured") from None

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("provider runtime must not write secrets")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("provider runtime must not update secrets")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        raise AssertionError("provider runtime must not delete secrets")


class FakeHTTPResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> FakeHTTPResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def read(self, amount: int = -1) -> bytes:
        return self._body if amount < 0 else self._body[:amount]


class FakeHTTPReadFailureResponse:
    def __init__(self, exception: http.client.HTTPException) -> None:
        self._exception = exception

    def __enter__(self) -> FakeHTTPReadFailureResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def read(self, amount: int = -1) -> bytes:
        raise self._exception


class RecordingOpenAIHTTP:
    def __init__(self, response_payload: dict[str, object]) -> None:
        self.response_payload = response_payload
        self.calls: list[dict[str, Any]] = []

    def __call__(self, request, *, timeout: int):
        body = json.loads(request.data.decode("utf-8"))
        headers = {key.lower(): value for key, value in request.header_items()}
        self.calls.append(
            {
                "url": request.full_url,
                "timeout": timeout,
                "headers": headers,
                "body": body,
            }
        )
        return FakeHTTPResponse(self.response_payload)


class RecordingOpenAIOpener:
    def __init__(self, http: RecordingOpenAIHTTP) -> None:
        self._http = http

    def open(self, request, *, timeout: int):
        return self._http(request, timeout=timeout)


class ProcessGlobalURLopenOpener:
    def open(self, request, *, timeout: int):
        return urllib.request.urlopen(request, timeout=timeout)


def build_process_global_urlopen_opener(*handlers):
    return ProcessGlobalURLopenOpener()


class RedirectResponse:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class SizedHTTPResponse:
    def __init__(self, body: bytes, *, headers: dict[str, str]) -> None:
        self._body = body
        self.headers = headers
        self.read_amounts: list[int] = []

    def read(self, amount: int) -> bytes:
        self.read_amounts.append(amount)
        return self._body[:amount]


class ClosableHTTPResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        self.close()
        return False

    def close(self) -> None:
        self.closed = True

    def read(self, amount: int) -> bytes:
        return self._body[:amount]


class StaticOpenAIOpener:
    def __init__(self, response: ClosableHTTPResponse) -> None:
        self._response = response

    def open(self, request, *, timeout: int):
        return self._response


class RaisingOpenAIOpener:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def open(self, request, *, timeout: int):
        raise self._error


class TrackingHTTPError(urllib.error.HTTPError):
    def __init__(self) -> None:
        super().__init__(
            "https://api.openai.com/v1/responses",
            500,
            "provider body marker",
            {},
            None,
        )
        self.was_closed = False

    def close(self) -> None:
        self.was_closed = True
        super().close()


class RecordingOpenAIHTTPReadFailure:
    def __init__(self, exception: http.client.HTTPException) -> None:
        self.exception = exception
        self.calls: list[dict[str, Any]] = []

    def __call__(self, request, *, timeout: int):
        body = json.loads(request.data.decode("utf-8"))
        headers = {key.lower(): value for key, value in request.header_items()}
        self.calls.append(
            {
                "url": request.full_url,
                "timeout": timeout,
                "headers": headers,
                "body": body,
            }
        )
        return FakeHTTPReadFailureResponse(self.exception)


class InvalidJSONHTTP:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, request, *, timeout: int):
        self.calls += 1
        return InvalidJSONHTTPResponse()


class InvalidJSONHTTPResponse:
    def __enter__(self) -> InvalidJSONHTTPResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def read(self, amount: int = -1) -> bytes:
        return b"{not-json"


class RaisingHTTP:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def __call__(self, request, *, timeout: int):
        self.calls += 1
        raise self.error


if __name__ == "__main__":
    unittest.main()
