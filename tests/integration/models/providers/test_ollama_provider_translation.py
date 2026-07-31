from __future__ import annotations

import json
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from tests.support.models.ollama_inference_runtime import (
    OLLAMA_PROVIDER_ID,
    FakeModelInferRequest,
    FakeOllamaContext,
    RecordingOllamaHTTP,
    RecordingOllamaOpener,
    load_ollama_provider_module,
    model_request_payload,
)
from tests.support.models.ollama_runtime import (
    OLLAMA_PLUGIN_ID,
)


class OllamaProviderRuntimeTests(unittest.TestCase):
    def test_ollama_handler_rejects_remote_model_before_disclosing_prompt(self) -> None:
        module = load_ollama_provider_module()
        prompt_sentinel = "prompt must not reach a remote Ollama model"
        remote_sentinel = "https://remote.private.example/models/llama"
        show_response = {
            "capabilities": ["completion"],
            "model_info": {},
            "remote_host": remote_sentinel,
        }
        fake_http = RecordingOllamaHTTP(
            {
                "response": "must not be returned",
                "done": True,
                "done_reason": "stop",
            },
            show_response=show_response,
        )

        with (
            patch(
                "urllib.request.build_opener",
                return_value=RecordingOllamaOpener(fake_http),
            ),
            self.assertRaises(module.OllamaProviderRuntimeError) as raised,
        ):
            module.handle_model_infer(
                FakeModelInferRequest(
                    model_request_payload(
                        (prompt_sentinel,),
                        model_id="llama3.2:test",
                    )
                ),
                FakeOllamaContext(settings={}),
            )

        self.assertEqual(str(raised.exception), "provider model details were invalid")
        self.assertNotIn(remote_sentinel, str(raised.exception))
        self.assertEqual(
            [call["method"] for call in fake_http.calls],
            ["GET", "POST"],
        )
        self.assertNotIn(prompt_sentinel, json.dumps(fake_http.calls, sort_keys=True))

    def test_ollama_handler_rejects_explicit_cloud_model_before_disclosing_prompt(
        self,
    ) -> None:
        module = load_ollama_provider_module()
        model_id = "gpt-oss:120b-cloud"
        prompt_sentinel = "explicit cloud prompt must remain local"
        fake_http = RecordingOllamaHTTP(
            {
                "model": model_id,
                "response": "must not be returned",
                "done": True,
                "done_reason": "stop",
            },
            tags_response={
                "models": [
                    {
                        "name": model_id,
                        "model": model_id,
                        "digest": "a" * 64,
                    }
                ]
            },
        )

        with (
            patch(
                "urllib.request.build_opener",
                return_value=RecordingOllamaOpener(fake_http),
            ),
            self.assertRaises(module.OllamaProviderRuntimeError) as raised,
        ):
            module.handle_model_infer(
                FakeModelInferRequest(
                    model_request_payload(
                        (prompt_sentinel,),
                        model_id=model_id,
                    )
                ),
                FakeOllamaContext(settings={}),
            )

        self.assertEqual(str(raised.exception), "provider model is unavailable")
        self.assertEqual([call["method"] for call in fake_http.calls], ["GET"])
        self.assertNotIn(prompt_sentinel, json.dumps(fake_http.calls, sort_keys=True))

    def test_ollama_handler_rejects_wrong_or_remote_generate_response(self) -> None:
        module = load_ollama_provider_module()
        prompt_sentinel = "local prompt response-validation sentinel"
        remote_sentinel = "https://remote.private.example/models/llama"
        cases = {
            "wrong_model": {
                "model": "other-model:latest",
                "response": "wrong model response",
                "done": True,
                "done_reason": "stop",
            },
            "remote_marker": {
                "model": "llama3.2:test",
                "remote_host": remote_sentinel,
                "response": "remote response",
                "done": True,
                "done_reason": "stop",
            },
        }

        for name, provider_response in cases.items():
            fake_http = RecordingOllamaHTTP(provider_response)
            with (
                self.subTest(name=name),
                patch(
                    "urllib.request.build_opener",
                    return_value=RecordingOllamaOpener(fake_http),
                ),
                self.assertRaises(module.OllamaProviderRuntimeError) as raised,
            ):
                module.handle_model_infer(
                    FakeModelInferRequest(
                        model_request_payload(
                            (prompt_sentinel,),
                            model_id="llama3.2:test",
                        )
                    ),
                    FakeOllamaContext(settings={}),
                )

            self.assertEqual(str(raised.exception), "provider response model was invalid")
            self.assertNotIn(prompt_sentinel, str(raised.exception))
            self.assertNotIn(remote_sentinel, str(raised.exception))
            self.assertEqual(
                [call["method"] for call in fake_http.calls],
                ["GET", "POST", "GET", "POST"],
            )

    def test_ollama_handler_invalid_json_failure_is_sanitized(self) -> None:
        module = load_ollama_provider_module()
        fake_http = RecordingOllamaHTTP(b"{not json")
        original_build_opener = urllib.request.build_opener
        urllib.request.build_opener = lambda *handlers: RecordingOllamaOpener(fake_http)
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
            urllib.request.build_opener = original_build_opener

        self.assertNotIn(prompt_text, str(raised.exception))

    def test_ollama_response_mapping_returns_model_infer_response(self) -> None:
        module = load_ollama_provider_module()

        payload = module._model_response_from_ollama_response(
            {
                "model": "llama3.2:test",
                "response": "local answer",
                "done": True,
                "done_reason": "stop",
            },
            expected_model_id="llama3.2:test",
        )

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

    def test_ollama_response_mapping_requires_terminal_done_and_exact_reason(self) -> None:
        module = load_ollama_provider_module()

        provider_stopped = module._model_response_from_ollama_response(
            {
                "model": "llama3.2:test",
                "response": "provider stopped response",
                "done": True,
                "done_reason": "unload",
            },
            expected_model_id="llama3.2:test",
        )
        self.assertEqual(provider_stopped["stop_reason"], "provider_stopped")

        for response in (
            {"model": "llama3.2:test", "response": "partial"},
            {
                "model": "llama3.2:test",
                "response": "partial",
                "done": False,
                "done_reason": "stop",
            },
            {
                "model": "llama3.2:test",
                "response": "partial",
                "done": 1,
                "done_reason": "stop",
            },
        ):
            with (
                self.subTest(response=response),
                self.assertRaisesRegex(
                    module.OllamaProviderRuntimeError,
                    "provider response was not terminal",
                ),
            ):
                module._model_response_from_ollama_response(
                    response,
                    expected_model_id="llama3.2:test",
                )

        for done_reason in (None, "", " stop", "stop ", 3):
            with (
                self.subTest(done_reason=done_reason),
                self.assertRaisesRegex(
                    module.OllamaProviderRuntimeError,
                    "provider response stop reason was invalid",
                ),
            ):
                module._model_response_from_ollama_response(
                    {
                        "model": "llama3.2:test",
                        "response": "terminal",
                        "done": True,
                        "done_reason": done_reason,
                    },
                    expected_model_id="llama3.2:test",
                )

    def test_ollama_response_mapping_rejects_missing_or_empty_text(self) -> None:
        module = load_ollama_provider_module()

        for response in (
            {"model": "llama3.2:test", "done": True, "done_reason": "stop"},
            {
                "model": "llama3.2:test",
                "response": "",
                "done": True,
                "done_reason": "stop",
            },
            {
                "model": "llama3.2:test",
                "response": 3,
                "done": True,
                "done_reason": "stop",
            },
        ):
            with (
                self.subTest(response=response),
                self.assertRaisesRegex(
                    module.OllamaProviderRuntimeError,
                    "provider response contained no output text",
                ),
            ):
                module._model_response_from_ollama_response(
                    response,
                    expected_model_id="llama3.2:test",
                )


if __name__ == "__main__":
    unittest.main()
