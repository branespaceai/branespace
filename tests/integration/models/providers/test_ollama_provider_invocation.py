from __future__ import annotations

import tempfile
import unittest
import urllib.error
import urllib.request

from branespace.app.services.connections import onboard_connection
from branespace.app.services.models.inference import (
    grant_model_inference_authority,
    invoke_local_model_inference,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.support.connections.fixtures import PLUGIN_SOURCE_ROOTS, initialized_home
from tests.support.models.ollama_inference_runtime import (
    OLLAMA_PROVIDER_ID,
    FailingVault,
    RecordingOllamaHTTP,
    RecordingOllamaOpener,
    activate_local_model_caller,
    assert_invocation_result_does_not_contain,
    assert_model_invocation_event_types,
    assert_model_invocation_events_do_not_contain,
    assert_text_does_not_contain,
    model_invocation_events,
    onboard_ollama_default_connection,
)
from tests.support.models.ollama_runtime import (
    OLLAMA_CONNECTION_TYPE_ID,
    OLLAMA_PLUGIN_ID,
    activate_ollama_plugin,
)
from tests.support.plugins.lifecycle import LOCAL_MODEL_CALLER_PLUGIN_ID


class OllamaProviderRuntimeTests(unittest.TestCase):
    def test_local_model_caller_ollama_smoke_path_uses_connection_authority_and_events(
        self,
    ) -> None:
        fake_http = RecordingOllamaHTTP(
            {
                "model": "llama3.2:test",
                "response": "Ollama smoke response.",
                "done": True,
                "done_reason": "stop",
            }
        )
        original_build_opener = urllib.request.build_opener
        urllib.request.build_opener = lambda *handlers: RecordingOllamaOpener(fake_http)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                vault = FailingVault()
                activate_ollama_plugin(app_home)
                activate_local_model_caller(app_home)

                onboarded = onboard_connection(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
                    display_name="Local Ollama",
                    settings={
                        "base_url": "http://localhost:11434",
                        "temperature": 0.25,
                        "top_p": 0.95,
                    },
                    secret_values={},
                    explicit_secret_refs={},
                    set_default=True,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="test-user",
                    vault=vault,
                )
                authority = grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    actor_id="test-user",
                )

                result = invoke_local_model_inference(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    input_text="Hello local Ollama",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=vault,
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.build_opener = original_build_opener

        self.assertEqual(onboarded.connection_type_id, OLLAMA_CONNECTION_TYPE_ID)
        self.assertEqual(onboarded.declaring_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(onboarded.secret_refs, {})
        self.assertTrue(onboarded.default_set)
        self.assertEqual(vault.calls, [])

        self.assertEqual(authority.status, "active")
        self.assertEqual(authority.caller_plugin_id, LOCAL_MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(authority.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertEqual(authority.risk_class, "high")
        self.assertEqual(authority.provider_id, OLLAMA_PROVIDER_ID)
        self.assertEqual(authority.provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(authority.provider_class, "local_runtime")
        self.assertEqual(authority.model_id, "llama3.2:test")
        self.assertEqual(authority.data_egress_class, "local_process")
        self.assertEqual(authority.connection_type_id, OLLAMA_CONNECTION_TYPE_ID)
        self.assertEqual(
            authority.authority_scope_schema_id,
            "model.infer.authority_scope.v1",
        )
        self.assertTrue(authority.authority_scope_digest)

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(result.caller_plugin_id, LOCAL_MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(result.requested_provider_id, OLLAMA_PROVIDER_ID)
        self.assertEqual(result.selected_provider_id, OLLAMA_PROVIDER_ID)
        self.assertEqual(result.selected_provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(result.selected_model_id, "llama3.2:test")
        self.assertEqual(result.text_outputs, ("Ollama smoke response.",))

        self.assertEqual(len(fake_http.calls), 4)
        call = fake_http.calls[-1]
        self.assertEqual(call["url"], "http://localhost:11434/api/generate")
        self.assertEqual(call["timeout"], 180)
        self.assertEqual(call["headers"]["content-type"], "application/json")
        self.assertNotIn("authorization", call["headers"])
        self.assertEqual(
            call["body"],
            {
                "model": "llama3.2:test",
                "prompt": "Hello local Ollama",
                "stream": False,
                "options": {"temperature": 0.25, "top_p": 0.95},
            },
        )

        assert_model_invocation_event_types(
            self,
            events=events,
            expected=(
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            ),
        )
        for event in events:
            event_text = str(event.payload)
            self.assertFalse(event.payload["payload_persisted"])
            self.assertFalse(event.payload["response_data_persisted"])
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="Hello local Ollama",
                label="prompt text in smoke invocation event",
            )
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="Ollama smoke response.",
                label="provider output in smoke invocation event",
            )

    def test_ollama_invocation_without_default_connection_fails_before_http(self) -> None:
        fake_http = RecordingOllamaHTTP({"response": "must not be called"})
        original_build_opener = urllib.request.build_opener
        urllib.request.build_opener = lambda *handlers: RecordingOllamaOpener(fake_http)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                vault = FailingVault()
                activate_ollama_plugin(app_home)
                activate_local_model_caller(app_home)
                grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    actor_id="test-user",
                )

                result = invoke_local_model_inference(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    input_text="No default connection",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=vault,
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.build_opener = original_build_opener

        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(result.invocation_reason, "provider handler raised an exception.")
        self.assertEqual(result.provider_error_reason, "provider handler raised an exception.")
        self.assertEqual(fake_http.calls, [])
        assert_model_invocation_event_types(
            self,
            events=events,
            expected=(
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
            ),
        )
        assert_model_invocation_events_do_not_contain(
            self,
            events=events,
            forbidden="No default connection",
            label="prompt text in missing default connection events",
        )

    def test_ollama_invalid_base_url_fails_before_http_and_sanitizes_failure(self) -> None:
        rejected_url = "https://ollama.com/api"
        fake_http = RecordingOllamaHTTP({"response": "must not be called"})
        original_build_opener = urllib.request.build_opener
        urllib.request.build_opener = lambda *handlers: RecordingOllamaOpener(fake_http)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                vault = FailingVault()
                activate_ollama_plugin(app_home)
                activate_local_model_caller(app_home)
                onboard_ollama_default_connection(
                    app_home,
                    settings={"base_url": rejected_url},
                    vault=vault,
                )
                grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    actor_id="test-user",
                )

                result = invoke_local_model_inference(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    input_text="Rejected URL prompt",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=vault,
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.build_opener = original_build_opener

        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(result.invocation_reason, "provider handler raised an exception.")
        self.assertEqual(result.provider_error_reason, "provider handler raised an exception.")
        self.assertEqual(fake_http.calls, [])
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=result,
            forbidden=rejected_url,
            label="rejected URL",
        )
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=result,
            forbidden="Rejected URL prompt",
            label="prompt text",
        )
        assert_model_invocation_event_types(
            self,
            events=events,
            expected=(
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
            ),
        )
        assert_model_invocation_events_do_not_contain(
            self,
            events=events,
            forbidden=rejected_url,
            label="rejected URL in invalid base URL events",
        )
        assert_model_invocation_events_do_not_contain(
            self,
            events=events,
            forbidden="Rejected URL prompt",
            label="prompt text in invalid base URL events",
        )

    def test_ollama_malformed_provider_response_fails_with_sanitized_error(self) -> None:
        fake_http = RecordingOllamaHTTP(
            {
                "model": "llama3.2:test",
                "response": "",
                "done": True,
                "done_reason": "stop",
            }
        )
        original_build_opener = urllib.request.build_opener
        urllib.request.build_opener = lambda *handlers: RecordingOllamaOpener(fake_http)
        prompt_text = "malformed response prompt"
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                vault = FailingVault()
                activate_ollama_plugin(app_home)
                activate_local_model_caller(app_home)
                onboard_ollama_default_connection(app_home, settings={}, vault=vault)
                grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    actor_id="test-user",
                )

                result = invoke_local_model_inference(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    input_text=prompt_text,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=vault,
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.build_opener = original_build_opener

        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(result.invocation_reason, "provider handler raised an exception.")
        self.assertEqual(result.provider_error_reason, "provider handler raised an exception.")
        self.assertEqual(len(fake_http.calls), 4)
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=result,
            forbidden=prompt_text,
            label="prompt text",
        )
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=result,
            forbidden="provider response contained no output text",
            label="provider runtime error",
        )
        assert_model_invocation_event_types(
            self,
            events=events,
            expected=(
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
            ),
        )
        assert_model_invocation_events_do_not_contain(
            self,
            events=events,
            forbidden=prompt_text,
            label="prompt text in malformed response events",
        )
        assert_model_invocation_events_do_not_contain(
            self,
            events=events,
            forbidden="provider response contained no output text",
            label="provider runtime error in malformed response events",
        )


if __name__ == "__main__":
    unittest.main()
