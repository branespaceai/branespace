from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
import urllib.request
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Any

from branespace.app.services.connections import onboard_connection
from branespace.app.services.model_inference import (
    grant_model_inference_authority,
    invoke_local_model_inference,
)
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.app.services.plugins.commands import activate_plugin, enable_plugin, install_plugin
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.events import Event
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    ModelInferenceRequest,
)
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound
from tests.test_connection_commands import PLUGIN_SOURCE_ROOTS, initialized_home
from tests.test_local_model_caller_plugin import LOCAL_MODEL_CALLER_PLUGIN_ID

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_PROVIDER_MODULE_PATH = PLUGIN_SOURCE_ROOTS[0] / "provider.ollama" / "ollama_provider.py"


class OllamaProviderRuntimeTests(unittest.TestCase):
    def test_ollama_manifest_declares_runtime_entrypoint_capability_and_settings(self) -> None:
        manifest_path = PLUGIN_SOURCE_ROOTS[0] / "provider.ollama" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(manifest["id"], OLLAMA_PLUGIN_ID)
        self.assertEqual(manifest["version"], "0.1.2")
        self.assertEqual(manifest["entrypoints"], {"python": "ollama_provider:register"})
        self.assertEqual(manifest["runtime_artifacts"], ["ollama_provider.py"])
        self.assertEqual(
            manifest["capabilities"],
            {
                "provides": [
                    {
                        "name": MODEL_INFER_CAPABILITY_NAME,
                        "risk_class": "high",
                        "contract_references": [
                            {
                                "steward_plugin_id": "ai.branespace.core.models",
                                "contract_id": "model.infer.v1",
                                "contract_digest": (
                                    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6"
                                    "715c4a36d4fbb58cf9118391"
                                ),
                            }
                        ],
                    }
                ],
                "requires": [],
            },
        )
        self.assertEqual(manifest["settings_schema"], {})
        self.assertEqual(len(manifest["connection_types"]), 1)

        connection_type = manifest["connection_types"][0]
        self.assertEqual(connection_type["id"], OLLAMA_CONNECTION_TYPE_ID)
        self.assertEqual(connection_type["secret_requirements"], {})
        self.assertEqual(connection_type["advertised_roles"], [MODEL_INFER_CAPABILITY_NAME])
        self.assertTrue(connection_type["default_recommended"])
        self.assertEqual(
            connection_type["settings_schema"],
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "base_url": {"type": "string"},
                    "temperature": {"type": "number"},
                    "top_p": {"type": "number"},
                },
                "required": [],
            },
        )

    def test_ollama_runtime_registers_model_provider_handler_and_authority(self) -> None:
        load_ollama_provider_module()
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_ollama_plugin(app_home)

            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )

        provider = next(
            descriptor
            for descriptor in runtime.active_capabilities.descriptors()
            if descriptor.provider_id == OLLAMA_PROVIDER_ID
        )
        handler = next(
            handler
            for handler in runtime.provider_handlers
            if handler.provider_id == OLLAMA_PROVIDER_ID
        )
        authority = next(
            authority
            for authority in runtime.model_inference_authorities
            if authority.provider_id == OLLAMA_PROVIDER_ID
        )
        sidecar = next(
            sidecar
            for sidecar in runtime.provider_contract_sidecars
            if sidecar.provider_id == OLLAMA_PROVIDER_ID
        )
        runtime_identity = next(
            identity
            for identity in runtime.activated_manifest_digests
            if identity.plugin_id == OLLAMA_PLUGIN_ID
        )
        self.assertEqual(provider.provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(provider.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertIs(provider.risk_class, RiskClass.HIGH)
        self.assertTrue(handler.accepts_context)
        self.assertEqual(authority.provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(authority.provider_class, "local_runtime")
        self.assertEqual(authority.data_egress_class, "local_process")
        self.assertEqual(authority.connection_type_id, OLLAMA_CONNECTION_TYPE_ID)
        self.assertEqual(sidecar.provider_plugin_id, OLLAMA_PLUGIN_ID)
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

    def test_ollama_request_payload_maps_text_model_generation_and_connection_options(
        self,
    ) -> None:
        module = load_ollama_provider_module()
        model_request = ModelInferenceRequest.from_payload(
            model_request_payload(
                ("Hello", "Ollama"),
                model_id="llama3.2:test",
                max_output_tokens=64,
            )
        )

        payload = module._ollama_request_payload(
            model_request,
            settings={"temperature": 0.7, "top_p": 0.9},
        )

        self.assertEqual(
            payload,
            {
                "model": "llama3.2:test",
                "prompt": "Hello\n\nOllama",
                "stream": False,
                "options": {
                    "num_predict": 64,
                    "temperature": 0.7,
                    "top_p": 0.9,
                },
            },
        )

    def test_ollama_request_payload_omits_options_when_not_supplied(self) -> None:
        module = load_ollama_provider_module()
        model_request = ModelInferenceRequest.from_payload(
            model_request_payload(("Hello Ollama",), model_id="llama3.2:test")
        )

        payload = module._ollama_request_payload(model_request, settings={})

        self.assertEqual(
            payload,
            {
                "model": "llama3.2:test",
                "prompt": "Hello Ollama",
                "stream": False,
            },
        )
        self.assertNotIn("options", payload)

    def test_ollama_request_payload_rejects_invalid_numeric_connection_options(
        self,
    ) -> None:
        module = load_ollama_provider_module()
        model_request = ModelInferenceRequest.from_payload(
            model_request_payload(("Hello Ollama",), model_id="llama3.2:test")
        )

        for settings in (
            {"temperature": -0.1},
            {"temperature": 2.1},
            {"top_p": 0},
            {"top_p": 1.1},
        ):
            with (
                self.subTest(settings=settings),
                self.assertRaisesRegex(
                    module.OllamaProviderRuntimeError,
                    "invalid provider option",
                ),
            ):
                module._ollama_request_payload(model_request, settings=settings)

    def test_ollama_base_url_normalization_accepts_loopback_api_roots(self) -> None:
        module = load_ollama_provider_module()

        self.assertIs(urllib.request.Request, module.urllib.request.Request)
        cases = {
            None: "http://localhost:11434/api",
            "http://localhost:11434": "http://localhost:11434/api",
            "http://localhost:11434/": "http://localhost:11434/api",
            "http://localhost:11434/api": "http://localhost:11434/api",
            "http://127.0.0.1:11434": "http://127.0.0.1:11434/api",
            "http://127.0.0.1:11434/": "http://127.0.0.1:11434/api",
            "http://127.0.0.1:11434/api": "http://127.0.0.1:11434/api",
            "http://[::1]:11434": "http://[::1]:11434/api",
            "http://[::1]:11434/": "http://[::1]:11434/api",
            "http://[::1]:11434/api": "http://[::1]:11434/api",
        }
        for raw_url, expected_url in cases.items():
            with self.subTest(raw_url=raw_url):
                settings = {} if raw_url is None else {"base_url": raw_url}
                self.assertEqual(module._ollama_base_url(settings), expected_url)

    def test_ollama_base_url_rejects_cloud_remote_and_ambiguous_urls(self) -> None:
        module = load_ollama_provider_module()

        rejected_urls = (
            "https://ollama.com/api",
            "https://localhost:11434/api",
            "http://ollama.com/api",
            "http://localhost/api",
            "http://127.0.0.1/api",
            "http://[::1]/api",
            "http://192.168.1.10:11434/api",
            "http://10.0.0.2:11434/api",
            "http://example.test:11434/api",
            "http://user:pass@localhost:11434/api",
            "http://localhost:11434/api/generate",
            "http://localhost:11434/api?x=1",
            "http://localhost:11434/api#fragment",
            "http://localhost:0/api",
            "http://localhost:notaport/api",
            "http://localhost:65536/api",
        )
        for raw_url in rejected_urls:
            with (
                self.subTest(raw_url=raw_url),
                self.assertRaisesRegex(
                    module.OllamaProviderRuntimeError,
                    "invalid local Ollama base URL",
                ),
            ):
                module._ollama_base_url({"base_url": raw_url})

    def test_ollama_handler_posts_generate_request_and_returns_model_response(self) -> None:
        module = load_ollama_provider_module()
        fake_http = RecordingOllamaHTTP({"response": "local handler answer"})
        fake_context = FakeOllamaContext(settings={"temperature": 0.7, "top_p": 0.9})
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            result = module.handle_model_infer(
                FakeModelInferRequest(
                    model_request_payload(
                        ("Hello", "local runtime"),
                        model_id="llama3.2:test",
                        max_output_tokens=64,
                    )
                ),
                fake_context,
            )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(fake_context.requested_connection_type_ids, [OLLAMA_CONNECTION_TYPE_ID])
        self.assertEqual(
            result,
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "local handler answer"}],
                "stop_reason": "complete",
                "usage": {},
                "provider_trace": {
                    "provider_id": OLLAMA_PROVIDER_ID,
                    "provider_plugin_id": OLLAMA_PLUGIN_ID,
                    "request_schema": "model.infer.request.v1",
                    "response_schema": "model.infer.response.v1",
                },
            },
        )
        self.assertEqual(len(fake_http.calls), 1)
        call = fake_http.calls[0]
        self.assertEqual(call["url"], "http://localhost:11434/api/generate")
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["timeout"], 30)
        self.assertEqual(call["headers"]["content-type"], "application/json")
        self.assertNotIn("authorization", call["headers"])
        self.assertEqual(
            call["body"],
            {
                "model": "llama3.2:test",
                "prompt": "Hello\n\nlocal runtime",
                "stream": False,
                "options": {
                    "num_predict": 64,
                    "temperature": 0.7,
                    "top_p": 0.9,
                },
            },
        )

    def test_ollama_handler_invalid_json_failure_is_sanitized(self) -> None:
        module = load_ollama_provider_module()
        fake_http = RecordingOllamaHTTP(b"{not json")
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        prompt_text = "do not leak this prompt"
        try:
            with self.assertRaisesRegex(
                module.OllamaProviderRuntimeError,
                "provider returned invalid JSON",
            ) as raised:
                module.handle_model_infer(
                    FakeModelInferRequest(
                        model_request_payload(
                            (prompt_text,),
                            model_id="llama3.2:test",
                        )
                    ),
                    FakeOllamaContext(settings={}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertNotIn(prompt_text, str(raised.exception))

    def test_ollama_response_mapping_returns_model_infer_response(self) -> None:
        module = load_ollama_provider_module()

        payload = module._model_response_from_ollama_response({"response": "local answer"})

        self.assertEqual(
            payload,
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "local answer"}],
                "stop_reason": "complete",
                "usage": {},
                "provider_trace": {
                    "provider_id": OLLAMA_PROVIDER_ID,
                    "provider_plugin_id": OLLAMA_PLUGIN_ID,
                    "request_schema": "model.infer.request.v1",
                    "response_schema": "model.infer.response.v1",
                },
            },
        )

    def test_ollama_response_mapping_rejects_missing_or_empty_text(self) -> None:
        module = load_ollama_provider_module()

        for response in ({}, {"response": ""}, {"response": 3}):
            with (
                self.subTest(response=response),
                self.assertRaisesRegex(
                    module.OllamaProviderRuntimeError,
                    "provider response contained no output text",
                ),
            ):
                module._model_response_from_ollama_response(response)

    def test_local_model_caller_ollama_smoke_path_uses_connection_authority_and_events(
        self,
    ) -> None:
        fake_http = RecordingOllamaHTTP({"response": "Ollama smoke response."})
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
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
            urllib.request.urlopen = original_urlopen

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

        self.assertEqual(len(fake_http.calls), 1)
        call = fake_http.calls[0]
        self.assertEqual(call["url"], "http://localhost:11434/api/generate")
        self.assertEqual(call["timeout"], 30)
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
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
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
            urllib.request.urlopen = original_urlopen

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
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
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
            urllib.request.urlopen = original_urlopen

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
        fake_http = RecordingOllamaHTTP({"response": ""})
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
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
            urllib.request.urlopen = original_urlopen

        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(result.invocation_reason, "provider handler raised an exception.")
        self.assertEqual(result.provider_error_reason, "provider handler raised an exception.")
        self.assertEqual(len(fake_http.calls), 1)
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


def activate_ollama_plugin(app_home: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=OLLAMA_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=OLLAMA_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=OLLAMA_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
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


def onboard_ollama_default_connection(
    app_home: Path,
    *,
    settings: dict[str, object],
    vault: FailingVault | None = None,
):
    return onboard_connection(
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
        display_name="Local Ollama",
        settings=settings,
        secret_values={},
        explicit_secret_refs={},
        set_default=True,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="test-user",
        vault=vault,
    )


def model_invocation_events(app_home: Path) -> list[Event]:
    with closing(connect_database(database_path(app_home))) as connection:
        return [
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type.startswith("kernel.model.invocation.")
        ]


def assert_model_invocation_event_types(
    testcase: unittest.TestCase,
    *,
    events: list[Event],
    expected: tuple[str, ...],
) -> None:
    testcase.assertEqual([event.event_type for event in events], list(expected))


def assert_model_invocation_events_do_not_contain(
    testcase: unittest.TestCase,
    *,
    events: list[Event],
    forbidden: str,
    label: str,
) -> None:
    for event in events:
        testcase.assertFalse(event.payload["payload_persisted"])
        testcase.assertFalse(event.payload["response_data_persisted"])
        assert_text_does_not_contain(
            testcase,
            text=str(event.payload),
            forbidden=forbidden,
            label=label,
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


def load_ollama_provider_module():
    spec = importlib.util.spec_from_file_location(
        "branespace_test_ollama_provider",
        OLLAMA_PROVIDER_MODULE_PATH,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("Unable to load Ollama provider runtime module.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeModelInferRequest:
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload


class FakeRuntimeConnection:
    def __init__(self, settings: dict[str, object]) -> None:
        self.settings = settings


class FakeOllamaContext:
    def __init__(self, *, settings: dict[str, object]) -> None:
        self.connection = FakeRuntimeConnection(settings)
        self.requested_connection_type_ids: list[str] = []

    def require_default_connection(self, connection_type_id: str) -> FakeRuntimeConnection:
        self.requested_connection_type_ids.append(connection_type_id)
        if connection_type_id != OLLAMA_CONNECTION_TYPE_ID:
            raise AssertionError(f"unexpected connection type id: {connection_type_id}")
        return self.connection


class RecordingOllamaHTTP:
    def __init__(self, response: dict[str, object] | bytes) -> None:
        self._response = response
        self.calls: list[Mapping[str, object]] = []

    def __call__(self, request, *, timeout: int):
        body = json.loads(request.data.decode("utf-8"))
        headers = {key.lower(): value for key, value in request.header_items()}
        self.calls.append(
            {
                "url": request.full_url,
                "method": request.get_method(),
                "timeout": timeout,
                "headers": headers,
                "body": body,
            }
        )
        if isinstance(self._response, bytes):
            response_body = self._response
        else:
            response_body = json.dumps(self._response).encode("utf-8")
        return FakeHTTPResponse(response_body)


class FailingVault:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self.calls.append(("has", str(secret_ref)))
        return False

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.calls.append(("read", str(secret_ref)))
        raise SecretNotFound("secret ref is not configured")

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", str(secret_ref)))
        raise AssertionError("Ollama smoke path must not store secrets")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", str(secret_ref)))
        raise AssertionError("Ollama smoke path must not update secrets")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", str(secret_ref)))
        raise AssertionError("Ollama smoke path must not delete secrets")


class FakeHTTPResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        return False

    def read(self) -> bytes:
        return self._body


def model_request_payload(
    input_text: tuple[str, ...],
    model_id: str,
    max_output_tokens: int | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": 1,
        "input": [{"type": "text", "text": text} for text in input_text],
        "model": {"requested_model_id": model_id},
        "metadata": {},
    }
    if max_output_tokens is not None:
        generation: dict[str, Any] = {"max_output_tokens": max_output_tokens}
        payload["generation"] = generation
    return payload


if __name__ == "__main__":
    unittest.main()
