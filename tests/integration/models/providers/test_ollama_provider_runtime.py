from __future__ import annotations

import json
import os
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    ModelInferenceRequest,
)
from tests.support.connections.fixtures import PLUGIN_SOURCE_ROOTS, initialized_home
from tests.support.models.ollama_inference_runtime import (
    OLLAMA_PROVIDER_ID,
    ClosableOllamaHTTPResponse,
    FakeModelInferRequest,
    FakeOllamaContext,
    RaisingOllamaOpener,
    RecordingOllamaHTTP,
    RecordingOllamaOpener,
    RedirectResponse,
    SizedOllamaHTTPResponse,
    StaticOllamaOpener,
    TrackingOllamaHTTPError,
    load_ollama_provider_module,
    model_request_payload,
    running_json_server,
)
from tests.support.models.ollama_runtime import (
    OLLAMA_CONNECTION_TYPE_ID,
    OLLAMA_PLUGIN_ID,
    activate_ollama_plugin,
)


class OllamaProviderRuntimeTests(unittest.TestCase):
    def test_ollama_manifest_declares_runtime_entrypoint_capability_and_settings(self) -> None:
        manifest_path = PLUGIN_SOURCE_ROOTS[0] / "provider.ollama" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], OLLAMA_PLUGIN_ID)
        self.assertEqual(manifest["version"], "0.1.9")
        self.assertEqual(manifest["entrypoints"], {"python": "ollama_provider:register"})
        self.assertEqual(
            manifest["runtime_artifacts"],
            ["ollama_provider.py", "branespace_ollama_http_transport.py"],
        )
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
                    },
                    {
                        "name": MODEL_EMBED_CAPABILITY_NAME,
                        "risk_class": "high",
                        "contract_references": [
                            {
                                "steward_plugin_id": "ai.branespace.core.models",
                                "contract_id": "model.embed.v1",
                                "contract_digest": (
                                    "sha256:1d47e3947e2c1b0e077af3d49fd68eb038c8cfc"
                                    "cf9ec02b948c89a9776a1cc33"
                                ),
                            }
                        ],
                    },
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
                "think": False,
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
                "think": False,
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

    def test_ollama_http_uses_direct_opener_without_ambient_proxies(self) -> None:
        module = load_ollama_provider_module()
        fake_http = RecordingOllamaHTTP({"response": "direct local response"})
        captured_handlers: list[object] = []
        original_build_opener = urllib.request.build_opener
        original_urlopen = urllib.request.urlopen

        def build_direct_opener(*handlers):
            captured_handlers.extend(handlers)
            return RecordingOllamaOpener(fake_http)

        def reject_ambient_urlopen(*args, **kwargs):
            raise AssertionError("Ollama must not use the process-global URL opener")

        urllib.request.build_opener = build_direct_opener
        urllib.request.urlopen = reject_ambient_urlopen
        try:
            response = module._post_ollama_json(
                url="http://127.0.0.1:11434/api/generate",
                payload={"prompt": "local only"},
                timeout=30,
            )
        finally:
            urllib.request.build_opener = original_build_opener
            urllib.request.urlopen = original_urlopen

        self.assertEqual(response, {"response": "direct local response"})
        self.assertEqual(len(captured_handlers), 2)
        proxy_handler = next(
            handler for handler in captured_handlers if type(handler) is urllib.request.ProxyHandler
        )
        self.assertIsInstance(proxy_handler, urllib.request.ProxyHandler)
        self.assertEqual(proxy_handler.proxies, {})
        self.assertEqual(
            len(
                [
                    handler
                    for handler in captured_handlers
                    if isinstance(handler, module._RejectOllamaRedirects)
                ]
            ),
            1,
        )
        self.assertEqual(len(fake_http.calls), 1)

    def test_ollama_http_bypasses_ambient_proxy_end_to_end(self) -> None:
        module = load_ollama_provider_module()
        with (
            running_json_server({"response": "proxied response"}) as proxy,
            running_json_server({"response": "direct response"}) as target,
            patch.dict(
                os.environ,
                {
                    "HTTP_PROXY": proxy.url,
                    "http_proxy": proxy.url,
                    "HTTPS_PROXY": proxy.url,
                    "https_proxy": proxy.url,
                    "ALL_PROXY": proxy.url,
                    "all_proxy": proxy.url,
                    "NO_PROXY": "",
                    "no_proxy": "",
                },
            ),
        ):
            negative_body = b'{"prompt":"negative control"}'
            negative_request = urllib.request.Request(
                f"{target.url}/api/generate",
                data=negative_body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.build_opener().open(negative_request, timeout=5) as response:
                response.read()

            self.assertEqual(proxy.request_bodies, [negative_body])
            self.assertEqual(target.request_bodies, [])
            proxy.request_bodies.clear()

            result = module._post_ollama_json(
                url=f"{target.url}/api/generate",
                payload={"prompt": "local only"},
                timeout=5,
            )

        self.assertEqual(result, {"response": "direct response"})
        self.assertEqual(proxy.request_bodies, [])
        self.assertEqual(
            target.request_bodies,
            [b'{"prompt":"local only"}'],
        )

    def test_ollama_response_body_limit_is_independent_of_content_length(self) -> None:
        module = load_ollama_provider_module()
        exact = SizedOllamaHTTPResponse(b"x" * 8, headers={"Content-Length": "8"})
        absent_length = SizedOllamaHTTPResponse(b"x" * 8, headers={})
        oversized = SizedOllamaHTTPResponse(b"x" * 9, headers={"Content-Length": "1"})
        chunked_oversized = SizedOllamaHTTPResponse(
            b"x" * 9,
            headers={"Transfer-Encoding": "chunked"},
        )

        self.assertEqual(module._read_ollama_response_body(exact, max_bytes=8), b"x" * 8)
        self.assertEqual(module._read_ollama_response_body(absent_length, max_bytes=8), b"x" * 8)
        for response in (oversized, chunked_oversized):
            with self.assertRaisesRegex(
                module.OllamaProviderRuntimeError,
                "provider response exceeded size limit",
            ):
                module._read_ollama_response_body(response, max_bytes=8)

        self.assertEqual(exact.read_amounts, [9])
        self.assertEqual(absent_length.read_amounts, [9])
        self.assertEqual(oversized.read_amounts, [9])
        self.assertEqual(chunked_oversized.read_amounts, [9])

    def test_ollama_post_closes_normal_oversized_and_http_error_responses(self) -> None:
        module = load_ollama_provider_module()
        normal = ClosableOllamaHTTPResponse(b"{}")
        oversized = ClosableOllamaHTTPResponse(b"x" * 9)
        http_errors = [TrackingOllamaHTTPError() for _ in range(3)]
        original_build_opener = urllib.request.build_opener
        original_limit = module.OLLAMA_MAX_RESPONSE_BYTES
        try:
            module.OLLAMA_MAX_RESPONSE_BYTES = 8
            urllib.request.build_opener = lambda *handlers: StaticOllamaOpener(normal)
            self.assertEqual(
                module._post_ollama_json(
                    url="http://127.0.0.1:11434/api/generate",
                    payload={"prompt": "local only"},
                    timeout=30,
                ),
                {},
            )

            urllib.request.build_opener = lambda *handlers: StaticOllamaOpener(oversized)
            with self.assertRaisesRegex(
                module.OllamaProviderRuntimeError,
                "provider response exceeded size limit",
            ):
                module._post_ollama_json(
                    url="http://127.0.0.1:11434/api/generate",
                    payload={"prompt": "local only"},
                    timeout=30,
                )

            for http_error in http_errors:
                urllib.request.build_opener = lambda *handlers, error=http_error: (
                    RaisingOllamaOpener(error)
                )
                with self.assertRaisesRegex(
                    module.OllamaProviderRuntimeError,
                    "provider HTTP failure",
                ):
                    module._post_ollama_json(
                        url="http://127.0.0.1:11434/api/generate",
                        payload={"prompt": "local only"},
                        timeout=30,
                    )
        finally:
            module.OLLAMA_MAX_RESPONSE_BYTES = original_limit
            urllib.request.build_opener = original_build_opener

        self.assertTrue(normal.closed)
        self.assertTrue(oversized.closed)
        self.assertTrue(all(http_error.was_closed for http_error in http_errors))

    def test_ollama_timeout_is_bounded_sanitized_and_not_retried(self) -> None:
        module = load_ollama_provider_module()
        sentinel = "private provider timeout detail"
        attempts: list[tuple[str, int]] = []

        class TimeoutOpener:
            def open(self, request, *, timeout: int):
                attempts.append((request.full_url, timeout))
                raise TimeoutError(sentinel)

        with (
            patch.object(
                module.urllib.request,
                "build_opener",
                return_value=TimeoutOpener(),
            ),
            self.assertRaisesRegex(
                module.OllamaProviderRuntimeError,
                "^provider timeout$",
            ) as raised,
        ):
            module._post_ollama_json(
                url="http://127.0.0.1:11434/api/generate",
                payload={"prompt": "local only"},
                timeout=module.OLLAMA_GENERATE_TIMEOUT_SECONDS,
            )

        self.assertEqual(
            attempts,
            [
                (
                    "http://127.0.0.1:11434/api/generate",
                    module.OLLAMA_GENERATE_TIMEOUT_SECONDS,
                )
            ],
        )
        self.assertNotIn(sentinel, str(raised.exception))

    def test_ollama_redirect_handler_fails_closed_and_closes_response(self) -> None:
        module = load_ollama_provider_module()
        response = RedirectResponse()

        with self.assertRaisesRegex(
            module.OllamaProviderRuntimeError,
            "provider HTTP failure",
        ):
            module._RejectOllamaRedirects().redirect_request(
                None,
                response,
                302,
                "Found",
                {},
                "https://attacker.invalid/collect",
            )

        self.assertTrue(response.closed)

    def test_ollama_handler_posts_generate_request_and_returns_model_response(self) -> None:
        module = load_ollama_provider_module()
        fake_http = RecordingOllamaHTTP(
            {
                "model": "llama3.2:test",
                "response": "local handler answer",
                "done": True,
                "done_reason": "stop",
            }
        )
        fake_context = FakeOllamaContext(settings={"temperature": 0.7, "top_p": 0.9})
        original_build_opener = urllib.request.build_opener
        urllib.request.build_opener = lambda *handlers: RecordingOllamaOpener(fake_http)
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
            urllib.request.build_opener = original_build_opener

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
        self.assertEqual(
            [(call["method"], call["url"]) for call in fake_http.calls],
            [
                ("GET", "http://localhost:11434/api/tags"),
                ("POST", "http://localhost:11434/api/show"),
                ("GET", "http://localhost:11434/api/tags"),
                ("POST", "http://localhost:11434/api/generate"),
            ],
        )
        call = fake_http.calls[-1]
        self.assertEqual(call["url"], "http://localhost:11434/api/generate")
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["timeout"], 180)
        self.assertEqual(call["headers"]["content-type"], "application/json")
        self.assertNotIn("authorization", call["headers"])
        self.assertEqual(
            call["body"],
            {
                "model": "llama3.2:test",
                "prompt": "Hello\n\nlocal runtime",
                "stream": False,
                "think": False,
                "options": {
                    "num_predict": 64,
                    "temperature": 0.7,
                    "top_p": 0.9,
                },
            },
        )


if __name__ == "__main__":
    unittest.main()
