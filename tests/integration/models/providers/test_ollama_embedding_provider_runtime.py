from __future__ import annotations

import http.client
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
from unittest.mock import patch

from branespace.app.services.connections import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.models.embedding import (
    grant_model_embedding_authority,
    invoke_model_embedding_with_trace,
)
from branespace.app.services.models.provider_options import (
    list_model_provider_options,
)
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.connections.fixtures import PLUGIN_SOURCE_ROOTS, initialized_home
from tests.support.models.ollama_embedding_runtime import (
    DIGEST_B,
    OLLAMA_CALLER_PLUGIN_ID,
    OLLAMA_EMBEDDING_TIMEOUT_SECONDS,
    OLLAMA_INFERENCE_PROVIDER_ID,
    FakeEmbeddingInvocationContext,
    MutableDigestOllamaHTTP,
    RaisingOllamaOpener,
    RecordingRegistrationContext,
    SequencedTagsOllamaHTTP,
    TrackingOllamaHTTPError,
    activated_ollama_embedding_environment,
    assert_sanitized_translation_failure,
    embedding_provider_response,
    embedding_request,
    load_ollama_provider_module,
    manifest_mapping,
    only_call,
    only_runtime_item,
    required_provider_callable,
    translate,
    unit_vector,
    vector_space,
)
from tests.support.models.ollama_runtime import (
    DIGEST_A,
    OLLAMA_CONNECTION_TYPE_ID,
    OLLAMA_EMBEDDING_DIMENSIONS,
    OLLAMA_EMBEDDING_MODEL_ID,
    OLLAMA_EMBEDDING_PROVIDER_ID,
    OLLAMA_PLUGIN_ID,
    RouteOllamaHTTP,
    activate_ollama_plugin,
    show_model,
    tag_model,
)


class OllamaEmbeddingManifestAndRegistrationTests(unittest.TestCase):
    def test_manifest_adds_a_separate_high_risk_embedding_contract(self) -> None:
        manifest = manifest_mapping()

        self.assertEqual(manifest["version"], "0.1.6")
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


if __name__ == "__main__":
    unittest.main()
