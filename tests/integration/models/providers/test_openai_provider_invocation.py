from __future__ import annotations

import http.client
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from branespace.app.services.connections import (
    onboard_connection,
)
from branespace.app.services.models.inference import (
    grant_model_inference_authority,
    invoke_local_model_inference,
    invoke_model_inference_with_trace,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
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
    InvalidJSONHTTP,
    RaisingHTTP,
    RecordingOpenAIHTTP,
    RecordingOpenAIHTTPReadFailure,
    RecordingReadableVault,
    RecordingReadWriteVault,
    activate_local_model_caller,
    activate_openai_caller_fixture,
    assert_authorization_header_matches,
    assert_invocation_result_does_not_contain,
    assert_text_does_not_contain,
    assert_vault_read_refs,
    build_process_global_urlopen_opener,
    create_openai_connection_and_default,
    grant_openai_model_infer,
    load_openai_provider_module,
    model_invocation_events,
    model_request,
    write_openai_caller_fixture,
)
from tests.support.plugins.lifecycle import LOCAL_MODEL_CALLER_PLUGIN_ID


class OpenAIProviderRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._original_build_opener = urllib.request.build_opener
        urllib.request.build_opener = build_process_global_urlopen_opener

    def tearDown(self) -> None:
        urllib.request.build_opener = self._original_build_opener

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


if __name__ == "__main__":
    unittest.main()
