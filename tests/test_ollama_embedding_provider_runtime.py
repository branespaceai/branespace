from __future__ import annotations

import http.client
import importlib.util
import json
import math
import os
import tempfile
import unittest
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from branespace.app.services.connections import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.model_embedding import (
    grant_model_embedding_authority,
    invoke_model_embedding_with_trace,
)
from branespace.app.services.model_provider_options import (
    ModelProviderOptionsQuery,
    list_model_provider_options,
)
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.app.services.plugins.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.permissions import RiskClass
from tests.test_connection_commands import PLUGIN_SOURCE_ROOTS, initialized_home
from tests.test_ollama_provider_runtime import activate_ollama_plugin

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OLLAMA_PLUGIN_DIRECTORY = PROJECT_ROOT / "plugins" / "provider.ollama"
OLLAMA_MANIFEST_PATH = OLLAMA_PLUGIN_DIRECTORY / "plugin.json"
OLLAMA_PROVIDER_MODULE_PATH = OLLAMA_PLUGIN_DIRECTORY / "ollama_provider.py"

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_INFERENCE_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_EMBEDDING_MODEL_ID = "qwen3-embedding:0.6b"
OLLAMA_INFERENCE_MODEL_ID = "qwen3:0.6b"
OLLAMA_EMBEDDING_DIMENSIONS = 1_024
OLLAMA_EMBEDDING_PREPROCESSING_ID = "ollama.embedding.raw_text.v1"
OLLAMA_EMBEDDING_TIMEOUT_SECONDS = 120
OLLAMA_DEFAULT_BASE_URL = "http://localhost:11434/api"
OLLAMA_CALLER_PLUGIN_ID = "ai.branespace.fixture.ollama_embedding_caller"
MODEL_PROVIDER_OPTIONS_SCHEMA_ID = "model.provider_options.v1"

DIGEST_A = "a" * 64
DIGEST_B = "b" * 64


class OllamaEmbeddingManifestAndRegistrationTests(unittest.TestCase):
    def test_manifest_adds_a_separate_high_risk_embedding_contract(self) -> None:
        manifest = manifest_mapping()

        self.assertEqual(manifest["version"], "0.1.5")
        provided = manifest["capabilities"]["provides"]
        self.assertEqual(
            [(item["name"], item["risk_class"]) for item in provided],
            [(MODEL_INFER_CAPABILITY_NAME, "high"), (MODEL_EMBED_CAPABILITY_NAME, "high")],
        )
        self.assertEqual(
            provided[1]["contract_references"],
            [
                {
                    "steward_plugin_id": "ai.branespace.core.models",
                    "contract_id": "model.embed.v1",
                    "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
                }
            ],
        )
        connection = manifest["connection_types"][0]
        self.assertEqual(connection["id"], OLLAMA_CONNECTION_TYPE_ID)
        self.assertEqual(connection["secret_requirements"], {})
        self.assertEqual(connection["advertised_roles"], [MODEL_INFER_CAPABILITY_NAME])

    def test_register_contributes_independent_handlers_authorities_sidecars_and_options(
        self,
    ) -> None:
        provider = load_ollama_provider_module()
        context = RecordingRegistrationContext()

        provider.register(context)

        self.assertEqual(
            [call["provider_id"] for call in context.capability_calls],
            [OLLAMA_INFERENCE_PROVIDER_ID, OLLAMA_EMBEDDING_PROVIDER_ID],
        )
        self.assertEqual(
            [call["capability_name"] for call in context.capability_calls],
            [MODEL_INFER_CAPABILITY_NAME, MODEL_EMBED_CAPABILITY_NAME],
        )
        self.assertEqual(
            [call["provider_id"] for call in context.options_calls],
            [OLLAMA_INFERENCE_PROVIDER_ID, OLLAMA_EMBEDDING_PROVIDER_ID],
        )
        embedding_authority = only_call(
            context.embedding_authority_calls,
            OLLAMA_EMBEDDING_PROVIDER_ID,
        )
        self.assertEqual(embedding_authority["provider_class"], "local_runtime")
        self.assertEqual(embedding_authority["data_egress_class"], "local_process")
        self.assertEqual(
            embedding_authority["connection_type_id"],
            OLLAMA_CONNECTION_TYPE_ID,
        )
        embedding_sidecar = only_call(context.contract_calls, OLLAMA_EMBEDDING_PROVIDER_ID)
        self.assertEqual(embedding_sidecar["contract_id"], "model.embed.v1")
        self.assertEqual(embedding_sidecar["contract_digest"], MODEL_EMBED_CONTRACT_DIGEST)

    def test_runtime_publishes_exact_embedding_descriptor_authority_sidecar_and_resolver(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_ollama_plugin(app_home)

            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )

        descriptors = {
            item.provider_id: item
            for item in runtime.active_capabilities.descriptors()
            if item.provider_plugin_id == OLLAMA_PLUGIN_ID
        }
        self.assertEqual(
            set(descriptors),
            {OLLAMA_INFERENCE_PROVIDER_ID, OLLAMA_EMBEDDING_PROVIDER_ID},
        )
        embedding_descriptor = descriptors[OLLAMA_EMBEDDING_PROVIDER_ID]
        self.assertEqual(embedding_descriptor.capability_name, MODEL_EMBED_CAPABILITY_NAME)
        self.assertIs(embedding_descriptor.risk_class, RiskClass.HIGH)

        handler = only_runtime_item(runtime.provider_handlers, OLLAMA_EMBEDDING_PROVIDER_ID)
        authority = only_runtime_item(
            runtime.model_embedding_authorities,
            OLLAMA_EMBEDDING_PROVIDER_ID,
        )
        sidecar = only_runtime_item(
            runtime.provider_contract_sidecars,
            OLLAMA_EMBEDDING_PROVIDER_ID,
        )
        resolver = only_runtime_item(
            runtime.model_provider_option_resolvers,
            OLLAMA_EMBEDDING_PROVIDER_ID,
        )

        self.assertTrue(handler.accepts_context)
        self.assertEqual(authority.provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(authority.provider_class, "local_runtime")
        self.assertEqual(authority.data_egress_class, "local_process")
        self.assertEqual(authority.connection_type_id, OLLAMA_CONNECTION_TYPE_ID)
        self.assertEqual(sidecar.capability_name, MODEL_EMBED_CAPABILITY_NAME)
        self.assertEqual(sidecar.contract_id, "model.embed.v1")
        self.assertEqual(sidecar.contract_digest, MODEL_EMBED_CONTRACT_DIGEST)
        self.assertEqual(resolver.provider_plugin_id, OLLAMA_PLUGIN_ID)


class OllamaEmbeddingProtocolTranslationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.provider = load_ollama_provider_module()

    def test_embedding_payload_preserves_exact_model_and_order_and_disables_truncation(
        self,
    ) -> None:
        model_request = ModelEmbeddingRequest.from_payload(
            embedding_request("first input", "second input")
        )

        payload = required_provider_callable(
            self.provider,
            "_ollama_embedding_request_payload",
        )(model_request)

        self.assertEqual(
            payload,
            {
                "model": OLLAMA_EMBEDDING_MODEL_ID,
                "input": ["first input", "second input"],
                "truncate": False,
            },
        )
        self.assertNotIn("options", payload)
        self.assertNotIn("temperature", json.dumps(payload))
        self.assertNotIn("top_p", json.dumps(payload))
        self.assertNotIn("purpose", payload)

    def test_embedding_handler_posts_exact_payload_to_settings_based_api_root(self) -> None:
        custom_base_url = "http://127.0.0.1:32114/api"
        http = RouteOllamaHTTP(
            tags_response={"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A)]},
            show_responses={
                OLLAMA_EMBEDDING_MODEL_ID: show_model(
                    capabilities=["embedding"],
                    dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
                )
            },
            embed_response=embedding_provider_response(
                [unit_vector(OLLAMA_EMBEDDING_DIMENSIONS, hot_index=0)],
            ),
        )
        context = FakeEmbeddingInvocationContext(
            settings={
                "base_url": custom_base_url,
                "temperature": 1.5,
                "top_p": 0.2,
            },
            vector_space=vector_space(),
        )

        with patch("urllib.request.build_opener", return_value=http):
            result = required_provider_callable(self.provider, "handle_model_embed")(
                SimpleNamespace(payload=embedding_request("ordered input")),
                context,
            )

        response = ModelEmbeddingResponse.from_payload(result)
        self.assertEqual(response.float_vectors[0][0:2], (1.0, 0.0))
        self.assertEqual(context.requested_connection_type_ids, [OLLAMA_CONNECTION_TYPE_ID])
        self.assertEqual(len(http.calls), 5)
        self.assertEqual(
            http.calls[0],
            {
                "url": f"{custom_base_url}/tags",
                "method": "GET",
                "timeout": 10,
                "body": None,
            },
        )
        self.assertEqual(
            http.calls[1],
            {
                "url": f"{custom_base_url}/show",
                "method": "POST",
                "timeout": 10,
                "body": {"model": OLLAMA_EMBEDDING_MODEL_ID},
            },
        )
        self.assertEqual(
            http.calls[2],
            {
                "url": f"{custom_base_url}/tags",
                "method": "GET",
                "timeout": 10,
                "body": None,
            },
        )
        self.assertEqual(
            http.calls[3],
            {
                "url": f"{custom_base_url}/embed",
                "method": "POST",
                "timeout": OLLAMA_EMBEDDING_TIMEOUT_SECONDS,
                "body": {
                    "model": OLLAMA_EMBEDDING_MODEL_ID,
                    "input": ["ordered input"],
                    "truncate": False,
                },
            },
        )
        self.assertEqual(
            http.calls[4],
            {
                "url": f"{custom_base_url}/tags",
                "method": "GET",
                "timeout": 10,
                "body": None,
            },
        )

    def test_embedding_handler_checks_actual_connection_before_disclosing_input(self) -> None:
        sentinel = "must not cross a drifted Ollama connection"
        http = RouteOllamaHTTP(
            tags_response={"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_B)]},
            embed_response=embedding_provider_response(
                [unit_vector(OLLAMA_EMBEDDING_DIMENSIONS)],
            ),
        )
        context = FakeEmbeddingInvocationContext(settings={}, vector_space=vector_space())

        with (
            patch("urllib.request.build_opener", return_value=http),
            self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
        ):
            required_provider_callable(self.provider, "handle_model_embed")(
                SimpleNamespace(payload=embedding_request(sentinel)),
                context,
            )

        self.assertEqual(str(raised.exception), "provider model revision changed")
        self.assertEqual([call["method"] for call in http.calls], ["GET"])
        self.assertNotIn(sentinel, json.dumps(http.calls, sort_keys=True))

    def test_embedding_handler_rejects_remote_show_metadata_before_disclosing_input(
        self,
    ) -> None:
        prompt_sentinel = "must remain inside the embedding caller"
        remote_sentinel = "https://remote.private.example/models/qwen"
        show_response = show_model(
            capabilities=["embedding"],
            dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
        )
        show_response["remote_host"] = remote_sentinel
        http = RouteOllamaHTTP(
            tags_response={"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A)]},
            show_responses={OLLAMA_EMBEDDING_MODEL_ID: show_response},
            embed_response=embedding_provider_response(
                [unit_vector(OLLAMA_EMBEDDING_DIMENSIONS)],
            ),
        )

        with (
            patch("urllib.request.build_opener", return_value=http),
            self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
        ):
            required_provider_callable(self.provider, "handle_model_embed")(
                SimpleNamespace(payload=embedding_request(prompt_sentinel)),
                FakeEmbeddingInvocationContext(settings={}, vector_space=vector_space()),
            )

        self.assertEqual(str(raised.exception), "provider model details were invalid")
        self.assertNotIn(remote_sentinel, str(raised.exception))
        self.assertEqual([call["method"] for call in http.calls], ["GET", "POST"])
        self.assertNotIn(prompt_sentinel, json.dumps(http.calls, sort_keys=True))

    def test_embedding_handler_rejects_explicit_cloud_model_before_disclosing_input(
        self,
    ) -> None:
        model_id = "embedding-model:cloud"
        prompt_sentinel = "explicit cloud embedding input must remain local"
        http = RouteOllamaHTTP(
            tags_response={"models": [tag_model(model_id, DIGEST_A)]},
            show_responses={
                model_id: show_model(
                    capabilities=["embedding"],
                    dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
                )
            },
            embed_response=embedding_provider_response(
                [unit_vector(OLLAMA_EMBEDDING_DIMENSIONS)],
                model_id=model_id,
            ),
        )

        with (
            patch("urllib.request.build_opener", return_value=http),
            self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
        ):
            required_provider_callable(self.provider, "handle_model_embed")(
                SimpleNamespace(payload=embedding_request(prompt_sentinel, model_id=model_id)),
                FakeEmbeddingInvocationContext(
                    settings={},
                    vector_space=vector_space(model_id=model_id),
                ),
            )

        self.assertEqual(str(raised.exception), "provider model is unavailable")
        self.assertEqual([call["method"] for call in http.calls], ["GET"])
        self.assertNotIn(prompt_sentinel, json.dumps(http.calls, sort_keys=True))

    def test_embedding_handler_discards_response_when_post_embed_digest_drifted(
        self,
    ) -> None:
        http = SequencedTagsOllamaHTTP(
            tag_responses=(
                {"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A)]},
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
        http.embed_response = embedding_provider_response(
            [unit_vector(OLLAMA_EMBEDDING_DIMENSIONS)],
        )
        context = FakeEmbeddingInvocationContext(settings={}, vector_space=vector_space())

        with (
            patch("urllib.request.build_opener", return_value=http),
            self.assertRaises(self.provider.OllamaProviderRuntimeError) as raised,
        ):
            required_provider_callable(self.provider, "handle_model_embed")(
                SimpleNamespace(payload=embedding_request("must be discarded")),
                context,
            )

        self.assertEqual(str(raised.exception), "provider model revision changed")
        self.assertEqual(
            [call["method"] for call in http.calls],
            ["GET", "POST", "GET", "POST", "GET"],
        )

    def test_response_batch_order_and_count_are_preserved(self) -> None:
        first = [3.0, 4.0, *([0.0] * (OLLAMA_EMBEDDING_DIMENSIONS - 2))]
        second = [0.0, 5.0, *([0.0] * (OLLAMA_EMBEDDING_DIMENSIONS - 2))]

        translated = translate(
            self.provider,
            response=embedding_provider_response([first, second]),
            texts=("first", "second"),
        )

        response = ModelEmbeddingResponse.from_payload(translated)
        self.assertEqual(len(response.float_vectors), 2)
        self.assertAlmostEqual(response.float_vectors[0][0], 0.6, places=6)
        self.assertAlmostEqual(response.float_vectors[0][1], 0.8, places=6)
        self.assertAlmostEqual(response.float_vectors[1][0], 0.0, places=6)
        self.assertAlmostEqual(response.float_vectors[1][1], 1.0, places=6)
        self.assertEqual(response.vector_space.payload, vector_space().payload)

    def test_wrong_cardinality_model_and_malformed_response_fail_closed(self) -> None:
        valid = unit_vector(OLLAMA_EMBEDDING_DIMENSIONS)
        remote_response = embedding_provider_response([valid, valid])
        remote_response["remote_host"] = "https://remote.private.example/models/qwen"
        cases: dict[str, Mapping[str, object]] = {
            "missing_vector": embedding_provider_response([valid]),
            "extra_vector": embedding_provider_response([valid, valid, valid]),
            "wrong_model": embedding_provider_response(
                [valid, valid],
                model_id="other-embedding:model",
            ),
            "remote_marker": remote_response,
            "missing_embeddings": {"model": OLLAMA_EMBEDDING_MODEL_ID},
            "embeddings_not_array": {
                "model": OLLAMA_EMBEDDING_MODEL_ID,
                "embeddings": "provider body sentinel",
            },
            "vector_not_array": {
                "model": OLLAMA_EMBEDDING_MODEL_ID,
                "embeddings": ["provider body sentinel", valid],
            },
        }

        for name, response in cases.items():
            with self.subTest(name=name):
                assert_sanitized_translation_failure(
                    self,
                    provider=self.provider,
                    response=response,
                    texts=("first", "second"),
                )

    def test_nonfinite_overflow_boolean_zero_and_mixed_dimension_vectors_fail_closed(
        self,
    ) -> None:
        valid = unit_vector(OLLAMA_EMBEDDING_DIMENSIONS)
        cases = {
            "nan": [math.nan, *([0.0] * (OLLAMA_EMBEDDING_DIMENSIONS - 1))],
            "positive_infinity": [
                math.inf,
                *([0.0] * (OLLAMA_EMBEDDING_DIMENSIONS - 1)),
            ],
            "negative_infinity": [
                -math.inf,
                *([0.0] * (OLLAMA_EMBEDDING_DIMENSIONS - 1)),
            ],
            "float32_overflow": [
                1.0e40,
                *([0.0] * (OLLAMA_EMBEDDING_DIMENSIONS - 1)),
            ],
            "boolean": [True, *([0.0] * (OLLAMA_EMBEDDING_DIMENSIONS - 1))],
            "zero": [0.0] * OLLAMA_EMBEDDING_DIMENSIONS,
            "mixed_dimensions": valid[:-1],
        }

        for name, invalid in cases.items():
            with self.subTest(name=name):
                assert_sanitized_translation_failure(
                    self,
                    provider=self.provider,
                    response=embedding_provider_response([valid, invalid]),
                    texts=("first", "second"),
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


class OllamaEmbeddingAuthorityAndFailureTests(unittest.TestCase):
    def test_changed_local_digest_invalidates_old_grant_before_embedding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            environment = activated_ollama_embedding_environment(Path(tmpdir))
            http = MutableDigestOllamaHTTP(digest=DIGEST_A)
            with patch("urllib.request.build_opener", return_value=http):
                grant = grant_model_embedding_authority(
                    home=environment.app_home,
                    caller_plugin_id=OLLAMA_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
                    model_id=OLLAMA_EMBEDDING_MODEL_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=environment.plugin_source_roots,
                    actor_id="test-user",
                )
                http.digest = DIGEST_B
                result = invoke_model_embedding_with_trace(
                    home=environment.app_home,
                    caller_plugin_id=OLLAMA_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=embedding_request("private drift sentinel"),
                    provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
                    plugin_source_roots=environment.plugin_source_roots,
                )

        self.assertEqual(grant.status, "active")
        self.assertEqual(result.invocation_result.invocation_state, "admission_denied")
        self.assertIsNone(result.invocation_result.response_envelope)
        self.assertEqual(
            [call for call in http.calls if call["url"].endswith("/embed")],
            [],
        )

    def test_options_transport_failure_is_sanitized_by_host(self) -> None:
        sentinel = "private catalog failure /Users/private/ollama.sock"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_ollama_plugin(app_home)
            connection = create_connection(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
                display_name="Ollama options failure",
                settings={},
                secret_refs={},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            set_global_default_connection(
                home=app_home,
                connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
                connection_id=connection.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with patch(
                "urllib.request.build_opener",
                return_value=RaisingOllamaOpener(urllib.error.URLError(sentinel)),
            ):
                result = list_model_provider_options(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
                )

        self.assertEqual(result.state, "unavailable")
        self.assertNotIn(sentinel, repr(result))

    def test_embedding_timeout_network_protocol_and_http_failures_are_sanitized(self) -> None:
        provider = load_ollama_provider_module()
        sentinel = "raw provider failure with private input"
        cases: tuple[tuple[Exception, str], ...] = (
            (TimeoutError(sentinel), "provider timeout"),
            (urllib.error.URLError(sentinel), "provider network failure"),
            (http.client.HTTPException(sentinel), "provider network failure"),
            (TrackingOllamaHTTPError(sentinel), "provider HTTP failure"),
        )

        for error, expected in cases:
            context = FakeEmbeddingInvocationContext(
                settings={},
                vector_space=vector_space(),
            )
            with (
                self.subTest(error=type(error).__name__),
                patch(
                    "urllib.request.build_opener",
                    return_value=RaisingOllamaOpener(error),
                ),
                self.assertRaises(provider.OllamaProviderRuntimeError) as raised,
            ):
                required_provider_callable(provider, "handle_model_embed")(
                    SimpleNamespace(payload=embedding_request("private input")),
                    context,
                )

            self.assertEqual(str(raised.exception), expected)
            self.assertNotIn(sentinel, str(raised.exception))
            self.assertNotIn("private input", str(raised.exception))


@unittest.skipUnless(
    os.environ.get("BRANESPACE_LIVE_OLLAMA") == "1",
    "set BRANESPACE_LIVE_OLLAMA=1 to run the local Ollama embedding smoke test",
)
class OllamaEmbeddingLiveSmokeTests(unittest.TestCase):
    def test_qwen3_embedding_0_6b(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            environment = activated_ollama_embedding_environment(Path(tmpdir))
            grant = grant_model_embedding_authority(
                home=environment.app_home,
                caller_plugin_id=OLLAMA_CALLER_PLUGIN_ID,
                provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
                model_id=OLLAMA_EMBEDDING_MODEL_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=environment.plugin_source_roots,
                actor_id="live-smoke",
            )
            traced = invoke_model_embedding_with_trace(
                home=environment.app_home,
                caller_plugin_id=OLLAMA_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=embedding_request("live Ollama embedding smoke"),
                provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
                plugin_source_roots=environment.plugin_source_roots,
            )

        self.assertEqual(grant.status, "active")
        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        response = ModelEmbeddingResponse.from_payload(invocation.response_envelope.data)
        vector_space_payload = response.vector_space.payload
        self.assertEqual(vector_space_payload["model_id"], OLLAMA_EMBEDDING_MODEL_ID)
        self.assertEqual(vector_space_payload["dimensions"], OLLAMA_EMBEDDING_DIMENSIONS)
        self.assertRegex(vector_space_payload["revision_id"], r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(vector_space_payload["normalization"], "unit_l2")
        self.assertEqual(len(response.float_vectors), 1)
        self.assertEqual(len(response.float_vectors[0]), OLLAMA_EMBEDDING_DIMENSIONS)
        norm = math.sqrt(math.fsum(value * value for value in response.float_vectors[0]))
        self.assertAlmostEqual(norm, 1.0, places=5)


def manifest_mapping() -> dict[str, Any]:
    return json.loads(OLLAMA_MANIFEST_PATH.read_text(encoding="utf-8"))


def load_ollama_provider_module():
    spec = importlib.util.spec_from_file_location(
        "test_ollama_embedding_provider_runtime_module",
        OLLAMA_PROVIDER_MODULE_PATH,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("Ollama provider module spec is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def required_provider_callable(provider, name: str):
    candidate = getattr(provider, name, None)
    if not callable(candidate):
        raise AssertionError(f"Ollama provider must define callable {name}")
    return candidate


def only_call(calls: list[dict[str, Any]], provider_id: str) -> dict[str, Any]:
    matches = [call for call in calls if call.get("provider_id") == provider_id]
    if len(matches) != 1:
        raise AssertionError(f"expected one registration for {provider_id}, got {len(matches)}")
    return matches[0]


def only_runtime_item(items, provider_id: str):
    matches = tuple(item for item in items if item.provider_id == provider_id)
    if len(matches) != 1:
        raise AssertionError(f"expected one runtime item for {provider_id}, got {len(matches)}")
    return matches[0]


def resolved_target(*, digest: str = DIGEST_A, dimensions: int) -> dict[str, object]:
    return {
        "revision_kind": "immutable",
        "revision_id": f"sha256:{digest}",
        "dimensions": dimensions,
        "query_preprocessing_id": OLLAMA_EMBEDDING_PREPROCESSING_ID,
        "document_preprocessing_id": OLLAMA_EMBEDDING_PREPROCESSING_ID,
        "normalization": "unit_l2",
    }


def vector_space(
    *,
    digest: str = DIGEST_A,
    dimensions: int = OLLAMA_EMBEDDING_DIMENSIONS,
    model_id: str = OLLAMA_EMBEDDING_MODEL_ID,
) -> ModelEmbeddingVectorSpace:
    return ModelEmbeddingVectorSpace.from_parts(
        provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
        provider_plugin_id=OLLAMA_PLUGIN_ID,
        provider_artifact_digest="sha256:" + "c" * 64,
        model_id=model_id,
        **resolved_target(digest=digest, dimensions=dimensions),
    )


def embedding_request(
    *texts: str,
    model_id: str = OLLAMA_EMBEDDING_MODEL_ID,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text} for text in texts],
        "purpose": "retrieval_document",
        "model": {"requested_model_id": model_id},
        "metadata": {},
    }


def unit_vector(dimensions: int, *, hot_index: int = 0) -> list[float]:
    values = [0.0] * dimensions
    values[hot_index] = 1.0
    return values


def embedding_provider_response(
    vectors: list[object],
    *,
    model_id: str = OLLAMA_EMBEDDING_MODEL_ID,
) -> dict[str, object]:
    return {
        "model": model_id,
        "embeddings": vectors,
        "total_duration": 1,
        "load_duration": 1,
        "prompt_eval_count": 1,
    }


def translate(
    provider,
    *,
    response: Mapping[str, object],
    texts: tuple[str, ...],
) -> Mapping[str, object]:
    return required_provider_callable(
        provider,
        "_model_embedding_response_from_ollama_response",
    )(
        response,
        model_request=ModelEmbeddingRequest.from_payload(embedding_request(*texts)),
        vector_space=vector_space(),
    )


def assert_sanitized_translation_failure(
    testcase: unittest.TestCase,
    *,
    provider,
    response: Mapping[str, object],
    texts: tuple[str, ...],
) -> None:
    with testcase.assertRaises(provider.OllamaProviderRuntimeError) as raised:
        translate(provider, response=response, texts=texts)
    testcase.assertNotIn("provider body sentinel", str(raised.exception))
    testcase.assertLessEqual(len(str(raised.exception)), 128)


def tag_model(model_id: str, digest: str) -> dict[str, object]:
    return {
        "name": model_id,
        "model": model_id,
        "modified_at": "2026-07-18T00:00:00Z",
        "size": 1,
        "digest": digest,
        "details": {},
    }


def show_model(
    *,
    capabilities: list[object],
    dimensions: int | None = None,
) -> dict[str, object]:
    architecture = "qwen3"
    model_info: dict[str, object] = {"general.architecture": architecture}
    if dimensions is not None:
        model_info[f"{architecture}.embedding_length"] = dimensions
    return {
        "capabilities": capabilities,
        "model_info": model_info,
        "details": {},
    }


def assert_options_envelope(
    testcase: unittest.TestCase,
    *,
    envelope: object,
    provider_id: str,
    capability_name: str,
) -> None:
    testcase.assertIs(type(envelope), dict)
    if type(envelope) is not dict:
        return
    testcase.assertEqual(envelope.get("schema_id"), MODEL_PROVIDER_OPTIONS_SCHEMA_ID)
    testcase.assertEqual(envelope.get("provider_id"), provider_id)
    testcase.assertEqual(envelope.get("capability_name"), capability_name)
    testcase.assertIs(type(envelope.get("options")), tuple)


class RecordingRegistrationContext:
    def __init__(self) -> None:
        self.capability_calls: list[dict[str, Any]] = []
        self.contract_calls: list[dict[str, Any]] = []
        self.inference_authority_calls: list[dict[str, Any]] = []
        self.embedding_authority_calls: list[dict[str, Any]] = []
        self.options_calls: list[dict[str, Any]] = []

    def provide_capability(self, **kwargs) -> None:
        self.capability_calls.append(dict(kwargs))

    def declare_provider_contract(self, **kwargs) -> None:
        self.contract_calls.append(dict(kwargs))

    def declare_model_inference_authority(self, **kwargs) -> None:
        self.inference_authority_calls.append(dict(kwargs))

    def declare_model_embedding_authority(self, **kwargs) -> None:
        self.embedding_authority_calls.append(dict(kwargs))

    def declare_model_provider_options(self, **kwargs) -> None:
        self.options_calls.append(dict(kwargs))


class FakeOptionsContext:
    def __init__(self, *, settings: Mapping[str, object]) -> None:
        self.settings = settings
        self.require_calls = 0

    def require_bound_connection_settings(self) -> Mapping[str, object]:
        self.require_calls += 1
        return self.settings


class FakeEmbeddingInvocationContext:
    def __init__(
        self,
        *,
        settings: Mapping[str, object],
        vector_space: ModelEmbeddingVectorSpace,
    ) -> None:
        self.connection = SimpleNamespace(settings=settings)
        self.operation_binding_context = SimpleNamespace(vector_space=vector_space)
        self.requested_connection_type_ids: list[str] = []

    def require_default_connection(self, connection_type_id: str):
        self.requested_connection_type_ids.append(connection_type_id)
        if connection_type_id != OLLAMA_CONNECTION_TYPE_ID:
            raise AssertionError(f"unexpected connection type id: {connection_type_id}")
        return self.connection


class FakeHTTPResponse:
    def __init__(self, payload: Mapping[str, object]) -> None:
        self._body = json.dumps(payload, allow_nan=True).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        return False

    def read(self, amount: int = -1) -> bytes:
        return self._body if amount < 0 else self._body[:amount]


class RouteOllamaHTTP:
    def __init__(
        self,
        *,
        tags_response: Mapping[str, object] | None = None,
        show_responses: Mapping[str, Mapping[str, object]] | None = None,
        default_show_response: Mapping[str, object] | None = None,
        embed_response: Mapping[str, object] | None = None,
        maximum_show_calls: int | None = None,
    ) -> None:
        self.tags_response = tags_response or {"models": []}
        self.show_responses = dict(show_responses or {})
        self.default_show_response = default_show_response
        self.embed_response = embed_response
        self.maximum_show_calls = maximum_show_calls
        self.calls: list[dict[str, Any]] = []
        self._show_call_count = 0

    def open(self, request, *, timeout: int):
        body = None if request.data is None else json.loads(request.data.decode("utf-8"))
        call = {
            "url": request.full_url,
            "method": request.get_method(),
            "timeout": timeout,
            "body": body,
        }
        self.calls.append(call)
        if request.full_url.endswith("/tags"):
            if request.get_method() != "GET" or body is not None:
                raise AssertionError("/api/tags must use GET without a body")
            return FakeHTTPResponse(self.tags_response)
        if request.full_url.endswith("/show"):
            if request.get_method() != "POST" or type(body) is not dict:
                raise AssertionError("/api/show must use POST JSON")
            self._show_call_count += 1
            if (
                self.maximum_show_calls is not None
                and self._show_call_count > self.maximum_show_calls
            ):
                raise AssertionError("Ollama catalog inspection exceeded its bound")
            model_id = body.get("model")
            if type(model_id) is not str:
                raise AssertionError("/api/show requires an exact model id")
            response = self.show_responses.get(model_id, self.default_show_response)
            if response is None:
                raise urllib.error.HTTPError(request.full_url, 404, "missing", {}, None)
            return FakeHTTPResponse(response)
        if request.full_url.endswith("/embed"):
            if request.get_method() != "POST" or type(body) is not dict:
                raise AssertionError("/api/embed must use POST JSON")
            if self.embed_response is None:
                raise AssertionError("unexpected /api/embed call")
            return FakeHTTPResponse(self.embed_response)
        raise AssertionError(f"unexpected Ollama endpoint: {request.full_url}")


class SequencedTagsOllamaHTTP(RouteOllamaHTTP):
    def __init__(
        self,
        *,
        tag_responses: tuple[Mapping[str, object], ...],
        show_responses: Mapping[str, Mapping[str, object]],
    ) -> None:
        if not tag_responses:
            raise ValueError("at least one tags response is required")
        super().__init__(
            tags_response=tag_responses[0],
            show_responses=show_responses,
        )
        self._tag_responses = tag_responses
        self._tag_response_index = 0

    def open(self, request, *, timeout: int):
        if request.full_url.endswith("/tags"):
            index = min(self._tag_response_index, len(self._tag_responses) - 1)
            self.tags_response = self._tag_responses[index]
            self._tag_response_index += 1
        return super().open(request, timeout=timeout)


class MutableDigestOllamaHTTP(RouteOllamaHTTP):
    def __init__(self, *, digest: str) -> None:
        super().__init__()
        self.digest = digest

    def open(self, request, *, timeout: int):
        if request.full_url.endswith("/tags"):
            self.tags_response = {"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, self.digest)]}
        elif request.full_url.endswith("/show"):
            self.show_responses = {
                OLLAMA_EMBEDDING_MODEL_ID: show_model(
                    capabilities=["embedding"],
                    dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
                )
            }
        return super().open(request, timeout=timeout)


class RaisingOllamaOpener:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def open(self, request, *, timeout: int):
        raise self.error


class FailOnOpenOllamaHTTP:
    def __init__(self) -> None:
        self.calls = 0

    def open(self, request, *, timeout: int):
        self.calls += 1
        raise AssertionError("invalid loopback settings must fail before HTTP")


class TrackingOllamaHTTPError(urllib.error.HTTPError):
    def __init__(self, sentinel: str) -> None:
        super().__init__(f"{OLLAMA_DEFAULT_BASE_URL}/embed", 500, sentinel, {}, None)


class ActivatedOllamaEmbeddingEnvironment:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
    ) -> None:
        self.app_home = app_home
        self.plugin_source_roots = plugin_source_roots


def activated_ollama_embedding_environment(root: Path) -> ActivatedOllamaEmbeddingEnvironment:
    app_home = initialized_home(str(root))
    caller_source_root = root / "plugins"
    plugin_source_roots = (caller_source_root, *PLUGIN_SOURCE_ROOTS)
    activate_ollama_plugin(app_home)
    write_ollama_embedding_caller(caller_source_root)
    install_plugin(
        home=app_home,
        plugin_id=OLLAMA_CALLER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=OLLAMA_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=OLLAMA_CALLER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    connection = create_connection(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
        connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
        display_name="Local Ollama embedding test",
        settings={},
        secret_refs={},
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    set_global_default_connection(
        home=app_home,
        connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
        connection_id=connection.connection_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    return ActivatedOllamaEmbeddingEnvironment(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
    )


def write_ollama_embedding_caller(source_root: Path) -> None:
    plugin_dir = source_root / "ollama_embedding_caller"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": OLLAMA_CALLER_PLUGIN_ID,
        "name": "Ollama Embedding Caller Fixture",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {
            "provides": [],
            "requires": [MODEL_EMBED_CAPABILITY_NAME],
            "contract_requirements": [
                {
                    "name": MODEL_EMBED_CAPABILITY_NAME,
                    "accepts": [
                        {
                            "steward_plugin_id": "ai.branespace.core.models",
                            "contract_id": "model.embed.v1",
                            "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
                        }
                    ],
                }
            ],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
