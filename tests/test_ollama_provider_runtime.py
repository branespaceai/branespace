from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
import urllib.request
from pathlib import Path
from typing import Any

from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.app.services.plugins.commands import activate_plugin, enable_plugin, install_plugin
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    ModelInferenceRequest,
)
from branespace.kernel.domain.permissions import RiskClass
from tests.test_connection_commands import PLUGIN_SOURCE_ROOTS, initialized_home

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_PROVIDER_MODULE_PATH = PLUGIN_SOURCE_ROOTS[0] / "provider.ollama" / "ollama_provider.py"


class OllamaProviderRuntimeTests(unittest.TestCase):
    def test_ollama_manifest_declares_runtime_entrypoint_capability_and_settings(self) -> None:
        manifest_path = PLUGIN_SOURCE_ROOTS[0] / "provider.ollama" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(manifest["id"], OLLAMA_PLUGIN_ID)
        self.assertEqual(manifest["entrypoints"], {"python": "ollama_provider:register"})
        self.assertEqual(
            manifest["capabilities"],
            {
                "provides": [{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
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
        self.assertEqual(provider.provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(provider.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertIs(provider.risk_class, RiskClass.HIGH)
        self.assertTrue(handler.accepts_context)
        self.assertEqual(authority.provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(authority.provider_class, "local_runtime")
        self.assertEqual(authority.data_egress_class, "local_process")
        self.assertEqual(authority.connection_type_id, OLLAMA_CONNECTION_TYPE_ID)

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
