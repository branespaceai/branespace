from __future__ import annotations

import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from branespace.app.services.models.provider_options import (
    ModelProviderOptionsQuery,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.models.ollama_embedding_runtime import (
    DIGEST_B,
    OLLAMA_DEFAULT_BASE_URL,
    OLLAMA_INFERENCE_MODEL_ID,
    OLLAMA_INFERENCE_PROVIDER_ID,
    FailOnOpenOllamaHTTP,
    FakeOptionsContext,
    SequencedTagsOllamaHTTP,
    assert_options_envelope,
    load_ollama_provider_module,
    required_provider_callable,
    resolved_target,
)
from tests.support.models.ollama_runtime import (
    DIGEST_A,
    OLLAMA_EMBEDDING_DIMENSIONS,
    OLLAMA_EMBEDDING_MODEL_ID,
    OLLAMA_EMBEDDING_PROVIDER_ID,
    RouteOllamaHTTP,
    show_model,
    tag_model,
)


class OllamaProviderOptionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.provider = load_ollama_provider_module()

    def test_catalog_uses_connection_settings_and_filters_capability_honestly(self) -> None:
        custom_base_url = "http://127.0.0.1:32115/api"
        models = [
            tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A),
            tag_model(OLLAMA_INFERENCE_MODEL_ID, DIGEST_B),
        ]
        http = RouteOllamaHTTP(
            tags_response={"models": models},
            show_responses={
                OLLAMA_EMBEDDING_MODEL_ID: show_model(
                    capabilities=["embedding"],
                    dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
                ),
                OLLAMA_INFERENCE_MODEL_ID: show_model(capabilities=["completion"]),
            },
        )
        embedding_context = FakeOptionsContext(
            settings={"base_url": custom_base_url, "temperature": 1.9, "top_p": 0.1}
        )
        inference_context = FakeOptionsContext(settings={"base_url": custom_base_url})
        query = ModelProviderOptionsQuery(requested_model_id=None, max_options=16)

        with patch("urllib.request.build_opener", return_value=http):
            embedding = required_provider_callable(
                self.provider,
                "resolve_ollama_embedding_options",
            )(query, embedding_context)
            inference = required_provider_callable(
                self.provider,
                "resolve_ollama_inference_options",
            )(query, inference_context)

        assert_options_envelope(
            self,
            envelope=embedding,
            provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
        )
        self.assertEqual(
            embedding["options"],
            (
                {
                    "model_id": OLLAMA_EMBEDDING_MODEL_ID,
                    "availability": "available",
                    "resolved_target": resolved_target(
                        digest=DIGEST_A,
                        dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
                    ),
                },
            ),
        )
        assert_options_envelope(
            self,
            envelope=inference,
            provider_id=OLLAMA_INFERENCE_PROVIDER_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        )
        self.assertEqual(
            inference["options"],
            (
                {
                    "model_id": OLLAMA_INFERENCE_MODEL_ID,
                    "availability": "available",
                    "resolved_target": None,
                },
            ),
        )
        self.assertEqual(embedding_context.require_calls, 1)
        self.assertEqual(inference_context.require_calls, 1)
        self.assertTrue(http.calls)
        for call in http.calls:
            self.assertTrue(call["url"].startswith(custom_base_url + "/"))
        show_calls = [call for call in http.calls if call["url"].endswith("/show")]
        self.assertTrue(show_calls)
        self.assertTrue(
            all(set(call["body"]) == {"model"} for call in show_calls),
        )

    def test_catalog_options_are_sorted_before_the_result_bound_is_applied(self) -> None:
        model_ids = ("zeta-embedding:latest", "alpha-embedding:latest")
        http = RouteOllamaHTTP(
            tags_response={
                "models": [
                    tag_model(model_ids[0], DIGEST_B),
                    tag_model(model_ids[1], DIGEST_A),
                ]
            },
            show_responses={
                model_id: show_model(
                    capabilities=["embedding"],
                    dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
                )
                for model_id in model_ids
            },
        )

        with patch("urllib.request.build_opener", return_value=http):
            envelope = required_provider_callable(
                self.provider,
                "resolve_ollama_embedding_options",
            )(
                ModelProviderOptionsQuery(requested_model_id=None, max_options=1),
                FakeOptionsContext(settings={}),
            )

        self.assertEqual(
            [option["model_id"] for option in envelope["options"]],
            ["alpha-embedding:latest"],
        )

    def test_exact_missing_or_wrong_capability_is_one_unavailable_option(self) -> None:
        exact_query = ModelProviderOptionsQuery(
            requested_model_id=OLLAMA_EMBEDDING_MODEL_ID,
            max_options=1,
        )
        cases = {
            "missing": RouteOllamaHTTP(tags_response={"models": []}),
            "wrong_capability": RouteOllamaHTTP(
                tags_response={"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A)]},
                show_responses={OLLAMA_EMBEDDING_MODEL_ID: show_model(capabilities=["completion"])},
            ),
        }

        for name, route_http in cases.items():
            with (
                self.subTest(name=name),
                patch(
                    "urllib.request.build_opener",
                    return_value=route_http,
                ),
            ):
                envelope = required_provider_callable(
                    self.provider,
                    "resolve_ollama_embedding_options",
                )(exact_query, FakeOptionsContext(settings={}))
            self.assertEqual(
                envelope["options"],
                (
                    {
                        "model_id": OLLAMA_EMBEDDING_MODEL_ID,
                        "availability": "unavailable",
                        "resolved_target": None,
                    },
                ),
            )

    def test_malformed_model_details_fail_closed_instead_of_advertising_availability(
        self,
    ) -> None:
        cases = {
            "capabilities_not_array": {
                "capabilities": "embedding",
                "model_info": {},
            },
            "missing_dimensions": show_model(capabilities=["embedding"]),
        }

        for name, show_response in cases.items():
            http = RouteOllamaHTTP(
                tags_response={"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A)]},
                show_responses={OLLAMA_EMBEDDING_MODEL_ID: show_response},
            )
            with (
                self.subTest(name=name),
                patch(
                    "urllib.request.build_opener",
                    return_value=http,
                ),
                self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
            ):
                required_provider_callable(
                    self.provider,
                    "resolve_ollama_embedding_options",
                )(
                    ModelProviderOptionsQuery(
                        requested_model_id=OLLAMA_EMBEDDING_MODEL_ID,
                        max_options=1,
                    ),
                    FakeOptionsContext(settings={}),
                )
            self.assertEqual(str(raised.exception), "provider model details were invalid")

    def test_remote_model_or_host_metadata_is_rejected_under_local_process_identity(
        self,
    ) -> None:
        sentinel = "https://remote.private.example/models/qwen"
        for field_name in ("remote_model", "remote_host"):
            show_response = show_model(
                capabilities=["embedding"],
                dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
            )
            show_response[field_name] = sentinel
            http = RouteOllamaHTTP(
                tags_response={"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A)]},
                show_responses={OLLAMA_EMBEDDING_MODEL_ID: show_response},
            )
            with (
                self.subTest(field_name=field_name),
                patch(
                    "urllib.request.build_opener",
                    return_value=http,
                ),
                self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
            ):
                required_provider_callable(
                    self.provider,
                    "resolve_ollama_embedding_options",
                )(
                    ModelProviderOptionsQuery(
                        requested_model_id=OLLAMA_EMBEDDING_MODEL_ID,
                        max_options=1,
                    ),
                    FakeOptionsContext(settings={}),
                )
            self.assertEqual(str(raised.exception), "provider model details were invalid")
            self.assertNotIn(sentinel, str(raised.exception))

    def test_remote_catalog_entry_fails_closed_under_local_process_identity(self) -> None:
        sentinel = "https://remote.private.example/models/qwen"
        for field_name in ("remote_model", "remote_host"):
            entry = tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A)
            entry[field_name] = sentinel
            http = RouteOllamaHTTP(tags_response={"models": [entry]})
            with (
                self.subTest(field_name=field_name),
                patch("urllib.request.build_opener", return_value=http),
                self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
            ):
                required_provider_callable(
                    self.provider,
                    "resolve_ollama_embedding_options",
                )(
                    ModelProviderOptionsQuery(requested_model_id=None, max_options=1),
                    FakeOptionsContext(settings={}),
                )
            self.assertEqual(
                str(raised.exception),
                "provider model options response was invalid",
            )
            self.assertNotIn(sentinel, str(raised.exception))

    def test_exact_local_model_ignores_unrelated_remote_catalog_entry(self) -> None:
        remote_entry = tag_model("remote-only:latest", DIGEST_B)
        remote_entry["remote_host"] = "https://ollama.example.invalid"
        http = RouteOllamaHTTP(
            tags_response={
                "models": [
                    remote_entry,
                    tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A),
                ]
            },
            show_responses={
                OLLAMA_EMBEDDING_MODEL_ID: show_model(
                    capabilities=["embedding"],
                    dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
                )
            },
        )

        with patch("urllib.request.build_opener", return_value=http):
            envelope = required_provider_callable(
                self.provider,
                "resolve_ollama_embedding_options",
            )(
                ModelProviderOptionsQuery(
                    requested_model_id=OLLAMA_EMBEDDING_MODEL_ID,
                    max_options=1,
                ),
                FakeOptionsContext(settings={}),
            )

        self.assertEqual(
            envelope["options"][0]["resolved_target"],
            resolved_target(
                digest=DIGEST_A,
                dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
            ),
        )

    def test_explicit_cloud_model_ids_are_never_advertised_as_local(self) -> None:
        cloud_model_ids = (
            "gpt-oss:120b-cloud",
            "glm-5:cloud",
            "qwen:CLOUD",
            "registry.example:11434/team/model:tag-cloud",
        )
        query_modes = {
            "list": lambda _model_id: ModelProviderOptionsQuery(
                requested_model_id=None,
                max_options=1,
            ),
            "exact": lambda model_id: ModelProviderOptionsQuery(
                requested_model_id=model_id,
                max_options=1,
            ),
        }

        for model_id in cloud_model_ids:
            for mode, query_factory in query_modes.items():
                http = RouteOllamaHTTP(
                    tags_response={"models": [tag_model(model_id, DIGEST_A)]},
                    show_responses={
                        model_id: show_model(
                            capabilities=["embedding"],
                            dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
                        )
                    },
                )
                with (
                    self.subTest(model_id=model_id, mode=mode),
                    patch("urllib.request.build_opener", return_value=http),
                ):
                    envelope = required_provider_callable(
                        self.provider,
                        "resolve_ollama_embedding_options",
                    )(
                        query_factory(model_id),
                        FakeOptionsContext(settings={}),
                    )

                if mode == "list":
                    self.assertEqual(envelope["options"], ())
                else:
                    self.assertEqual(
                        envelope["options"],
                        (
                            {
                                "model_id": model_id,
                                "availability": "unavailable",
                                "resolved_target": None,
                            },
                        ),
                    )
                self.assertEqual([call["method"] for call in http.calls], ["GET"])

    def test_target_resolution_rechecks_tags_after_show_and_rejects_digest_drift(
        self,
    ) -> None:
        http = SequencedTagsOllamaHTTP(
            tag_responses=(
                {"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A)]},
                {"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_B)]},
            ),
            show_responses={
                OLLAMA_EMBEDDING_MODEL_ID: show_model(
                    capabilities=["embedding"],
                    dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
                )
            },
        )

        with patch("urllib.request.build_opener", return_value=http):
            envelope = required_provider_callable(
                self.provider,
                "resolve_ollama_embedding_options",
            )(
                ModelProviderOptionsQuery(
                    requested_model_id=OLLAMA_EMBEDDING_MODEL_ID,
                    max_options=1,
                ),
                FakeOptionsContext(settings={}),
            )

        self.assertEqual(
            envelope["options"],
            (
                {
                    "model_id": OLLAMA_EMBEDDING_MODEL_ID,
                    "availability": "unavailable",
                    "resolved_target": None,
                },
            ),
        )
        self.assertEqual(
            [(call["method"], call["url"]) for call in http.calls],
            [
                ("GET", f"{OLLAMA_DEFAULT_BASE_URL}/tags"),
                ("POST", f"{OLLAMA_DEFAULT_BASE_URL}/show"),
                ("GET", f"{OLLAMA_DEFAULT_BASE_URL}/tags"),
            ],
        )

    def test_catalog_inspection_and_result_are_bounded(self) -> None:
        models = [tag_model(f"completion-{index}:latest", f"{index:064x}") for index in range(300)]
        http = RouteOllamaHTTP(
            tags_response={"models": models},
            default_show_response=show_model(capabilities=["completion"]),
            maximum_show_calls=256,
        )

        with (
            patch("urllib.request.build_opener", return_value=http),
            self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
        ):
            required_provider_callable(
                self.provider,
                "resolve_ollama_embedding_options",
            )(
                ModelProviderOptionsQuery(requested_model_id=None, max_options=1),
                FakeOptionsContext(settings={}),
            )

        self.assertEqual(
            str(raised.exception),
            "provider model options response was invalid",
        )
        show_calls = [call for call in http.calls if call["url"].endswith("/show")]
        self.assertEqual(show_calls, [])

    def test_catalog_transport_failure_aborts_without_retrying_other_models(self) -> None:
        http = RouteOllamaHTTP(
            tags_response={
                "models": [
                    tag_model("alpha:latest", DIGEST_A),
                    tag_model("beta:latest", DIGEST_B),
                ]
            },
            show_responses={},
        )

        with (
            patch("urllib.request.build_opener", return_value=http),
            self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
        ):
            required_provider_callable(
                self.provider,
                "resolve_ollama_embedding_options",
            )(
                ModelProviderOptionsQuery(requested_model_id=None, max_options=1),
                FakeOptionsContext(settings={}),
            )

        self.assertEqual(str(raised.exception), "provider HTTP failure")
        self.assertEqual(
            [call["method"] for call in http.calls],
            ["GET", "POST"],
        )

    def test_catalog_discovery_has_one_overall_deadline(self) -> None:
        models = [tag_model(f"completion-{index}:latest", f"{index:064x}") for index in range(256)]
        http = RouteOllamaHTTP(
            tags_response={"models": models},
            default_show_response=show_model(capabilities=["completion"]),
            maximum_show_calls=1,
        )

        with (
            patch("urllib.request.build_opener", return_value=http),
            patch.object(
                self.provider,
                "monotonic",
                side_effect=(0.0, 0.0, 0.0, 0.0, 0.0, 31.0),
            ),
            self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
        ):
            required_provider_callable(
                self.provider,
                "resolve_ollama_embedding_options",
            )(
                ModelProviderOptionsQuery(requested_model_id=None, max_options=1),
                FakeOptionsContext(settings={}),
            )

        self.assertEqual(str(raised.exception), "provider timeout")
        self.assertEqual([call["method"] for call in http.calls], ["GET", "POST"])

    def test_catalog_deadline_is_checked_after_terminal_show_response(self) -> None:
        queries = {
            "list_no_match": ModelProviderOptionsQuery(
                requested_model_id=None,
                max_options=1,
            ),
            "exact_wrong_capability": ModelProviderOptionsQuery(
                requested_model_id=OLLAMA_EMBEDDING_MODEL_ID,
                max_options=1,
            ),
        }

        for name, query in queries.items():
            http = RouteOllamaHTTP(
                tags_response={"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A)]},
                show_responses={OLLAMA_EMBEDDING_MODEL_ID: show_model(capabilities=["completion"])},
            )
            with (
                self.subTest(name=name),
                patch("urllib.request.build_opener", return_value=http),
                patch.object(
                    self.provider,
                    "monotonic",
                    side_effect=(0.0, 0.0, 0.0, 0.0, 31.0),
                ),
                self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
            ):
                required_provider_callable(
                    self.provider,
                    "resolve_ollama_embedding_options",
                )(
                    query,
                    FakeOptionsContext(settings={}),
                )

            self.assertEqual(str(raised.exception), "provider timeout")
            self.assertEqual([call["method"] for call in http.calls], ["GET", "POST"])

    def test_catalog_get_and_show_post_bypass_proxies_and_reject_redirects(self) -> None:
        http = RouteOllamaHTTP(
            tags_response={"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A)]},
            show_responses={
                OLLAMA_EMBEDDING_MODEL_ID: show_model(
                    capabilities=["embedding"],
                    dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
                )
            },
        )
        handler_batches: list[tuple[object, ...]] = []

        def build_opener(*handlers):
            handler_batches.append(handlers)
            return http

        with patch("urllib.request.build_opener", side_effect=build_opener):
            envelope = required_provider_callable(
                self.provider,
                "resolve_ollama_embedding_options",
            )(
                ModelProviderOptionsQuery(requested_model_id=None, max_options=1),
                FakeOptionsContext(settings={}),
            )

        self.assertEqual(len(envelope["options"]), 1)
        self.assertEqual(
            [(call["method"], call["url"]) for call in http.calls],
            [
                ("GET", f"{OLLAMA_DEFAULT_BASE_URL}/tags"),
                ("POST", f"{OLLAMA_DEFAULT_BASE_URL}/show"),
                ("GET", f"{OLLAMA_DEFAULT_BASE_URL}/tags"),
            ],
        )
        self.assertEqual(len(handler_batches), 3)
        for handlers in handler_batches:
            proxy_handlers = [
                handler for handler in handlers if isinstance(handler, urllib.request.ProxyHandler)
            ]
            self.assertEqual(len(proxy_handlers), 1)
            self.assertEqual(proxy_handlers[0].proxies, {})
            self.assertTrue(
                any(
                    isinstance(handler, self.provider._RejectOllamaRedirects)
                    for handler in handlers
                )
            )

    def test_invalid_nonloopback_settings_fail_before_catalog_http(self) -> None:
        context = FakeOptionsContext(settings={"base_url": "http://192.168.1.20:11434/api"})
        http = FailOnOpenOllamaHTTP()

        with (
            patch("urllib.request.build_opener", return_value=http),
            self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
        ):
            required_provider_callable(
                self.provider,
                "resolve_ollama_embedding_options",
            )(
                ModelProviderOptionsQuery(requested_model_id=None, max_options=1),
                context,
            )

        self.assertEqual(str(raised.exception), "invalid local Ollama base URL")
        self.assertEqual(context.require_calls, 1)
        self.assertEqual(http.calls, 0)


if __name__ == "__main__":
    unittest.main()
