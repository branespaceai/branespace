from __future__ import annotations

import copy
import http.client
import importlib.util
import json
import math
import tempfile
import unittest
import urllib.error
import urllib.request
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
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
from branespace.app.services.model_inference import grant_model_inference_authority
from branespace.app.services.model_provider_options import (
    ModelProviderOptionsQuery,
    list_model_provider_options,
    resolve_model_provider_option,
)
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.app.services.plugins.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.json_values import to_json_compatible
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.plugins import PluginManifest
from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound
from branespace.kernel.services.plugins.connection_type_catalog import connection_type_digest
from tests.test_connection_commands import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OPENAI_PLUGIN_DIRECTORY = PROJECT_ROOT / "plugins" / "provider.openai"
OPENAI_MANIFEST_PATH = OPENAI_PLUGIN_DIRECTORY / "plugin.json"
OPENAI_PROVIDER_MODULE_PATH = OPENAI_PLUGIN_DIRECTORY / "openai_provider.py"

OPENAI_INFERENCE_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.openai.embedding"
OPENAI_EMBEDDINGS_URL = "https://api.openai.com/v1/embeddings"
OPENAI_EMBEDDING_SMALL = "text-embedding-3-small"
OPENAI_EMBEDDING_LARGE = "text-embedding-3-large"
OPENAI_EMBEDDING_DIMENSIONS = {
    OPENAI_EMBEDDING_SMALL: 1_536,
    OPENAI_EMBEDDING_LARGE: 3_072,
}
OPENAI_EMBEDDING_PREPROCESSING_ID = "openai.embedding.raw_text.v1"
OPENAI_CALLER_PLUGIN_ID = "ai.branespace.fixture.openai_embedding_caller"
MODEL_PROVIDER_OPTIONS_SCHEMA_ID = "model.provider_options.v1"


class OpenAIEmbeddingManifestTests(unittest.TestCase):
    def test_manifest_adds_a_separate_high_risk_embedding_provider_contract(self) -> None:
        manifest = manifest_mapping()

        self.assertEqual(manifest["version"], "0.1.4")
        provided = manifest["capabilities"]["provides"]
        self.assertEqual(
            [(item["name"], item["risk_class"]) for item in provided],
            [(MODEL_INFER_CAPABILITY_NAME, "high"), (MODEL_EMBED_CAPABILITY_NAME, "high")],
        )
        embedding = provided[1]
        self.assertEqual(
            embedding["contract_references"],
            [
                {
                    "steward_plugin_id": "ai.branespace.core.models",
                    "contract_id": "model.embed.v1",
                    "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
                }
            ],
        )

    def test_embedding_reuses_the_account_connection_without_digest_churn(self) -> None:
        manifest_data = manifest_mapping()
        connection_data = manifest_data["connection_types"][0]

        self.assertEqual(connection_data["id"], OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(connection_data["advertised_roles"], [MODEL_INFER_CAPABILITY_NAME])
        self.assertEqual(tuple(connection_data["secret_requirements"]), ("api_key",))

        current = PluginManifest.from_source_mapping(manifest_data).connection_types[0]
        prior_manifest_data = copy.deepcopy(manifest_data)
        prior_manifest_data["version"] = "0.1.3"
        prior_manifest_data["capabilities"]["provides"] = prior_manifest_data["capabilities"][
            "provides"
        ][:1]
        prior = PluginManifest.from_source_mapping(prior_manifest_data).connection_types[0]

        self.assertEqual(connection_type_digest(current), connection_type_digest(prior))


class OpenAIEmbeddingTargetAndTranslationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.provider = load_openai_provider_module()

    def test_static_target_resolution_is_exact_and_connection_free(self) -> None:
        expected = {
            OPENAI_EMBEDDING_SMALL: resolved_target(
                model_id=OPENAI_EMBEDDING_SMALL,
                dimensions=1_536,
            ),
            OPENAI_EMBEDDING_LARGE: resolved_target(
                model_id=OPENAI_EMBEDDING_LARGE,
                dimensions=3_072,
            ),
        }

        for model_id, target in expected.items():
            with self.subTest(model_id=model_id):
                self.assertEqual(
                    required_provider_callable(
                        self.provider,
                        "resolve_openai_embedding_target",
                    )(model_id),
                    target,
                )

        with self.assertRaises(self.provider.OpenAIProviderRuntimeError):
            required_provider_callable(
                self.provider,
                "resolve_openai_embedding_target",
            )("gpt-5.6")

    def test_exact_embeddings_payload_uses_float_output_and_native_dimensions(self) -> None:
        request = embedding_request(
            "first input",
            "second input",
            purpose="retrieval_query",
        )

        payload = required_provider_callable(
            self.provider,
            "_openai_embedding_request_payload",
        )(ModelEmbeddingRequest.from_payload(request))

        self.assertEqual(
            payload,
            {
                "model": OPENAI_EMBEDDING_SMALL,
                "input": ["first input", "second input"],
                "encoding_format": "float",
            },
        )
        self.assertNotIn("dimensions", payload)
        self.assertNotIn("purpose", payload)
        self.assertNotIn("user", payload)

    def test_shuffled_provider_indices_are_restored_to_exact_input_order(self) -> None:
        first = unit_vector(1_536, hot_index=0)
        second = unit_vector(1_536, hot_index=1)
        provider_response = openai_embedding_response(
            model_id=OPENAI_EMBEDDING_SMALL,
            indexed_vectors=((1, second), (0, first)),
        )

        translated = translate(
            self.provider,
            response=provider_response,
            texts=("first", "second"),
        )

        response = ModelEmbeddingResponse.from_payload(translated)
        self.assertEqual(len(response.float_vectors), 2)
        self.assertEqual(response.float_vectors[0][0:2], (1.0, 0.0))
        self.assertEqual(response.float_vectors[1][0:2], (0.0, 1.0))
        self.assertEqual(response.payload["vector_space"], vector_space().payload)

    def test_non_unit_provider_vector_is_emitted_in_declared_unit_l2_space(self) -> None:
        provider_vector = [3.0, 4.0, *([0.0] * 1_534)]
        translated = translate(
            self.provider,
            response=openai_embedding_response(
                model_id=OPENAI_EMBEDDING_SMALL,
                indexed_vectors=((0, provider_vector),),
            ),
            texts=("only input",),
        )

        response = ModelEmbeddingResponse.from_payload(translated)
        emitted = response.float_vectors[0]
        self.assertAlmostEqual(emitted[0], 0.6, places=6)
        self.assertAlmostEqual(emitted[1], 0.8, places=6)
        self.assertAlmostEqual(
            math.sqrt(math.fsum(component * component for component in emitted)),
            1.0,
            places=6,
        )
        self.assertEqual(response.vector_space.payload["normalization"], "unit_l2")

    def test_missing_duplicate_out_of_range_and_non_integer_indices_fail_closed(self) -> None:
        vector = unit_vector(1_536)
        cases = {
            "missing": ((0, vector),),
            "duplicate": ((0, vector), (0, vector)),
            "out_of_range": ((0, vector), (2, vector)),
            "negative": ((-1, vector), (1, vector)),
            "boolean": ((True, vector), (1, vector)),
            "floating": ((0.0, vector), (1, vector)),
        }

        for name, indexed_vectors in cases.items():
            with self.subTest(name=name):
                response = openai_embedding_response(
                    model_id=OPENAI_EMBEDDING_SMALL,
                    indexed_vectors=indexed_vectors,
                )
                assert_sanitized_translation_failure(
                    self,
                    provider=self.provider,
                    response=response,
                    texts=("first", "second"),
                )

    def test_wrong_model_and_malformed_vector_shapes_fail_closed(self) -> None:
        valid = unit_vector(1_536)
        cases = {
            "wrong_model": openai_embedding_response(
                model_id=OPENAI_EMBEDDING_LARGE,
                indexed_vectors=((0, valid),),
            ),
            "missing_dimension": openai_embedding_response(
                model_id=OPENAI_EMBEDDING_SMALL,
                indexed_vectors=((0, valid[:-1]),),
            ),
            "extra_dimension": openai_embedding_response(
                model_id=OPENAI_EMBEDDING_SMALL,
                indexed_vectors=((0, [*valid, 0.0]),),
            ),
            "not_an_array": {
                "object": "list",
                "model": OPENAI_EMBEDDING_SMALL,
                "data": [{"object": "embedding", "index": 0, "embedding": "provider body"}],
            },
            "missing_data": {
                "object": "list",
                "model": OPENAI_EMBEDDING_SMALL,
            },
        }

        for name, response in cases.items():
            with self.subTest(name=name):
                assert_sanitized_translation_failure(
                    self,
                    provider=self.provider,
                    response=response,
                    texts=("only input",),
                )

    def test_nonfinite_float32_overflow_boolean_and_zero_vectors_fail_closed(self) -> None:
        cases = {
            "nan": [math.nan, *([0.0] * 1_535)],
            "positive_infinity": [math.inf, *([0.0] * 1_535)],
            "negative_infinity": [-math.inf, *([0.0] * 1_535)],
            "float32_overflow": [1.0e40, *([0.0] * 1_535)],
            "boolean": [True, *([0.0] * 1_535)],
            "zero": [0.0] * 1_536,
        }

        for name, values in cases.items():
            with self.subTest(name=name):
                response = openai_embedding_response(
                    model_id=OPENAI_EMBEDDING_SMALL,
                    indexed_vectors=((0, values),),
                )
                assert_sanitized_translation_failure(
                    self,
                    provider=self.provider,
                    response=response,
                    texts=("only input",),
                )

    def test_mixed_dimensions_fail_before_any_provider_neutral_response_escapes(self) -> None:
        response = openai_embedding_response(
            model_id=OPENAI_EMBEDDING_SMALL,
            indexed_vectors=(
                (0, unit_vector(1_536, hot_index=0)),
                (1, unit_vector(1_535, hot_index=1)),
            ),
        )

        assert_sanitized_translation_failure(
            self,
            provider=self.provider,
            response=response,
            texts=("first", "second"),
        )


class OpenAIProviderOptionsContributionTests(unittest.TestCase):
    def test_register_contributes_inference_and_embedding_options_separately(self) -> None:
        provider = load_openai_provider_module()
        context = RecordingRegistrationContext()

        provider.register(context)

        self.assertEqual(
            [call["provider_id"] for call in context.model_provider_options_calls],
            [OPENAI_INFERENCE_PROVIDER_ID, OPENAI_EMBEDDING_PROVIDER_ID],
        )
        for call in context.model_provider_options_calls:
            self.assertEqual(set(call), {"provider_id", "resolver"})
            self.assertTrue(callable(call["resolver"]))

        query = ModelProviderOptionsQuery(requested_model_id=None, max_options=64)
        inference = context.model_provider_options_calls[0]["resolver"](query, object())
        embedding = context.model_provider_options_calls[1]["resolver"](query, object())

        assert_options_envelope(
            self,
            envelope=inference,
            provider_id=OPENAI_INFERENCE_PROVIDER_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        )
        assert_options_envelope(
            self,
            envelope=embedding,
            provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
        )
        self.assertEqual(
            [option["model_id"] for option in embedding["options"]],
            [OPENAI_EMBEDDING_SMALL, OPENAI_EMBEDDING_LARGE],
        )
        self.assertEqual(
            [option["resolved_target"] for option in embedding["options"]],
            [
                resolved_target(model_id=OPENAI_EMBEDDING_SMALL, dimensions=1_536),
                resolved_target(model_id=OPENAI_EMBEDDING_LARGE, dimensions=3_072),
            ],
        )

        self.assertEqual(
            context.model_provider_options_calls[0]["resolver"](query, object()),
            inference,
        )
        self.assertEqual(
            context.model_provider_options_calls[1]["resolver"](query, object()),
            embedding,
        )
        self.assertNotIn("secret", json.dumps([inference, embedding], sort_keys=True).casefold())
        self.assertNotIn("api_key", json.dumps([inference, embedding], sort_keys=True))

    def test_static_options_work_through_the_host_without_a_default_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )

            inference = list_model_provider_options(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                provider_id=OPENAI_INFERENCE_PROVIDER_ID,
            )
            embedding = list_model_provider_options(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
            )
            exact = resolve_model_provider_option(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                runtime_snapshot=runtime,
                provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
                model_id=OPENAI_EMBEDDING_SMALL,
            )

        self.assertEqual(inference.state, "ready")
        self.assertEqual([option.model_id for option in inference.options], ["gpt-5.5"])
        self.assertEqual(embedding.state, "ready")
        self.assertEqual(
            {option.model_id for option in embedding.options},
            {OPENAI_EMBEDDING_SMALL, OPENAI_EMBEDDING_LARGE},
        )
        self.assertEqual(exact.model_id, OPENAI_EMBEDDING_SMALL)
        self.assertIsNotNone(exact.vector_space)
        assert exact.vector_space is not None
        self.assertEqual(exact.vector_space.dimensions, 1_536)


class OpenAIEmbeddingRuntimeRegistrationTests(unittest.TestCase):
    def test_runtime_publishes_separate_handler_authority_resolver_sidecar_and_options(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)

            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )

        descriptors = {
            item.provider_id: item
            for item in runtime.active_capabilities.descriptors()
            if item.provider_plugin_id == OPENAI_PLUGIN_ID
        }
        self.assertEqual(
            set(descriptors),
            {OPENAI_INFERENCE_PROVIDER_ID, OPENAI_EMBEDDING_PROVIDER_ID},
        )
        self.assertEqual(
            descriptors[OPENAI_EMBEDDING_PROVIDER_ID].capability_name,
            MODEL_EMBED_CAPABILITY_NAME,
        )
        handler = only_by_provider(runtime.provider_handlers, OPENAI_EMBEDDING_PROVIDER_ID)
        authority = only_by_provider(
            runtime.model_embedding_authorities,
            OPENAI_EMBEDDING_PROVIDER_ID,
        )
        sidecar = only_by_provider(
            runtime.provider_contract_sidecars,
            OPENAI_EMBEDDING_PROVIDER_ID,
        )
        option_refs = runtime.model_provider_option_resolvers
        option_ref = only_by_provider(option_refs, OPENAI_EMBEDDING_PROVIDER_ID)

        self.assertTrue(handler.accepts_context)
        self.assertEqual(authority.provider_class, "cloud_api")
        self.assertEqual(authority.data_egress_class, "external_provider")
        self.assertEqual(authority.connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        envelope = option_ref.resolve(
            ModelProviderOptionsQuery(
                requested_model_id=OPENAI_EMBEDDING_SMALL,
                max_options=1,
            ),
            object(),
        )
        self.assertEqual(
            envelope["options"][0]["resolved_target"],
            resolved_target(model_id=OPENAI_EMBEDDING_SMALL, dimensions=1_536),
        )
        self.assertEqual(sidecar.capability_name, MODEL_EMBED_CAPABILITY_NAME)
        self.assertEqual(sidecar.contract_id, "model.embed.v1")
        self.assertEqual(sidecar.contract_digest, MODEL_EMBED_CONTRACT_DIGEST)
        self.assertEqual(option_ref.provider_plugin_id, OPENAI_PLUGIN_ID)


class OpenAIEmbeddingTypedInvocationTests(unittest.TestCase):
    def test_typed_path_reuses_one_account_connection_and_restores_index_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            environment = activated_openai_embedding_environment(Path(tmpdir))
            vault = RecordingReadableVault({"env:OPENAI_API_KEY": "sk-openai-embedding-test"})
            fake_http = RecordingOpenAIHTTP(
                openai_embedding_response(
                    model_id=OPENAI_EMBEDDING_SMALL,
                    indexed_vectors=(
                        (1, unit_vector(1_536, hot_index=1)),
                        (0, unit_vector(1_536, hot_index=0)),
                    ),
                )
            )
            grant_model_embedding_authority(
                home=environment.app_home,
                caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
                model_id=OPENAI_EMBEDDING_SMALL,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=environment.plugin_source_roots,
                actor_id="test-user",
            )

            with patch(
                "urllib.request.build_opener", return_value=RecordingOpenAIOpener(fake_http)
            ):
                traced = invoke_model_embedding_with_trace(
                    home=environment.app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=embedding_request("first input", "second input"),
                    provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
                    plugin_source_roots=environment.plugin_source_roots,
                    vault=vault,
                )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "succeeded")
            self.assertIsNotNone(invocation.response_envelope)
            assert invocation.response_envelope is not None
            response = ModelEmbeddingResponse.from_payload(invocation.response_envelope.data)
            self.assertEqual(response.float_vectors[0][0:2], (1.0, 0.0))
            self.assertEqual(response.float_vectors[1][0:2], (0.0, 1.0))
            self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
            self.assertEqual(len(fake_http.calls), 1)
            self.assertEqual(fake_http.calls[0]["url"], OPENAI_EMBEDDINGS_URL)
            self.assertEqual(
                fake_http.calls[0]["body"],
                {
                    "model": OPENAI_EMBEDDING_SMALL,
                    "input": ["first input", "second input"],
                    "encoding_format": "float",
                },
            )

    def test_inference_authority_cannot_authorize_openai_embedding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            environment = activated_openai_embedding_environment(Path(tmpdir))
            grant_model_inference_authority(
                home=environment.app_home,
                caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                provider_id=OPENAI_INFERENCE_PROVIDER_ID,
                model_id="gpt-5.6",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=environment.plugin_source_roots,
                actor_id="test-user",
            )
            vault = FailOnReadVault()
            fake_http = FailOnOpenHTTP()

            with patch("urllib.request.build_opener", return_value=fake_http):
                result = invoke_model_embedding_with_trace(
                    home=environment.app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=embedding_request("must remain undisclosed"),
                    provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
                    plugin_source_roots=environment.plugin_source_roots,
                    vault=vault,
                )

            self.assertEqual(result.invocation_result.invocation_state, "admission_denied")
            self.assertIsNone(result.invocation_result.response_envelope)

    def test_provider_failure_leaks_no_prompt_secret_header_or_body_to_core(self) -> None:
        prompt = "private OpenAI embedding prompt sentinel"
        secret = "sk-openai-private-sentinel"
        provider_body = "provider diagnostic body sentinel"
        with tempfile.TemporaryDirectory() as tmpdir:
            environment = activated_openai_embedding_environment(Path(tmpdir))
            grant_model_embedding_authority(
                home=environment.app_home,
                caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
                model_id=OPENAI_EMBEDDING_SMALL,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=environment.plugin_source_roots,
                actor_id="test-user",
            )
            vault = RecordingReadableVault({"env:OPENAI_API_KEY": secret})
            opener = RaisingOpenAIOpener(
                urllib.error.URLError(f"{provider_body}; Authorization: Bearer {secret}; {prompt}")
            )

            with patch("urllib.request.build_opener", return_value=opener):
                traced = invoke_model_embedding_with_trace(
                    home=environment.app_home,
                    caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=embedding_request(prompt),
                    provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
                    plugin_source_roots=environment.plugin_source_roots,
                    vault=vault,
                )
            durable_text = json.dumps(
                [to_json_compatible(event.payload) for event in events(environment.app_home)],
                sort_keys=True,
            )
            public_text = json.dumps(
                {
                    "invocation_reason": traced.invocation_result.invocation_reason,
                    "provider_error_reason": traced.invocation_result.provider_error_reason,
                    "response_error": traced.invocation_result.response_error,
                },
                sort_keys=True,
            )

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
        for forbidden in (prompt, secret, provider_body, "Authorization"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, durable_text)
                self.assertNotIn(forbidden, public_text)


class OpenAITransportSanitizationRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.provider = load_openai_provider_module()

    def test_timeout_network_protocol_and_http_errors_are_sanitized(self) -> None:
        sentinel = "raw provider failure sentinel"
        cases: tuple[Exception, str] = (
            (TimeoutError(sentinel), "provider timeout"),
            (urllib.error.URLError(sentinel), "provider network failure"),
            (http.client.HTTPException(sentinel), "provider network failure"),
            (TrackingHTTPError(sentinel), "provider HTTP failure"),
        )

        for error, expected in cases:
            with self.subTest(error=type(error).__name__):
                with (
                    patch(
                        "urllib.request.build_opener",
                        return_value=RaisingOpenAIOpener(error),
                    ),
                    self.assertRaises(self.provider.OpenAIProviderRuntimeError) as raised,
                ):
                    self.provider._post_openai_json(
                        url=OPENAI_EMBEDDINGS_URL,
                        payload={
                            "model": OPENAI_EMBEDDING_SMALL,
                            "input": ["private input"],
                            "encoding_format": "float",
                        },
                        api_key="sk-private",
                        organization_id="org_test",
                        timeout=30,
                    )
                self.assertEqual(str(raised.exception), expected)
                self.assertNotIn(sentinel, str(raised.exception))


def manifest_mapping() -> dict[str, Any]:
    return json.loads(OPENAI_MANIFEST_PATH.read_text(encoding="utf-8"))


def load_openai_provider_module():
    spec = importlib.util.spec_from_file_location(
        "test_openai_embedding_provider_runtime_module",
        OPENAI_PROVIDER_MODULE_PATH,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("OpenAI provider module spec is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def required_provider_callable(provider, name: str):
    candidate = getattr(provider, name, None)
    if not callable(candidate):
        raise AssertionError(f"OpenAI provider must define callable {name}")
    return candidate


def resolved_target(*, model_id: str, dimensions: int) -> dict[str, object]:
    return {
        "revision_kind": "provider_managed",
        "revision_id": model_id,
        "dimensions": dimensions,
        "query_preprocessing_id": OPENAI_EMBEDDING_PREPROCESSING_ID,
        "document_preprocessing_id": OPENAI_EMBEDDING_PREPROCESSING_ID,
        "normalization": "unit_l2",
    }


def vector_space(
    *,
    model_id: str = OPENAI_EMBEDDING_SMALL,
) -> ModelEmbeddingVectorSpace:
    return ModelEmbeddingVectorSpace.from_parts(
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        provider_plugin_id=OPENAI_PLUGIN_ID,
        provider_artifact_digest="sha256:" + "a" * 64,
        model_id=model_id,
        **resolved_target(
            model_id=model_id,
            dimensions=OPENAI_EMBEDDING_DIMENSIONS[model_id],
        ),
    )


def embedding_request(
    *texts: str,
    purpose: str = "retrieval_document",
    model_id: str = OPENAI_EMBEDDING_SMALL,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text} for text in texts],
        "purpose": purpose,
        "model": {"requested_model_id": model_id},
        "metadata": {},
    }


def unit_vector(dimensions: int, *, hot_index: int = 0) -> list[float]:
    values = [0.0] * dimensions
    values[hot_index] = 1.0
    return values


def openai_embedding_response(
    *,
    model_id: str,
    indexed_vectors: tuple[tuple[object, object], ...],
) -> dict[str, object]:
    return {
        "object": "list",
        "model": model_id,
        "data": [
            {
                "object": "embedding",
                "index": index,
                "embedding": values,
            }
            for index, values in indexed_vectors
        ],
        "usage": {"prompt_tokens": 1, "total_tokens": 1},
    }


def translate(
    provider,
    *,
    response: Mapping[str, object],
    texts: tuple[str, ...],
    model_id: str = OPENAI_EMBEDDING_SMALL,
) -> Mapping[str, object]:
    translator = required_provider_callable(
        provider,
        "_model_embedding_response_from_openai_response",
    )
    return translator(
        response,
        model_request=ModelEmbeddingRequest.from_payload(
            embedding_request(*texts, model_id=model_id)
        ),
        vector_space=vector_space(model_id=model_id),
    )


def assert_sanitized_translation_failure(
    testcase: unittest.TestCase,
    *,
    provider,
    response: Mapping[str, object],
    texts: tuple[str, ...],
) -> None:
    sentinel = "provider body"
    with testcase.assertRaises(provider.OpenAIProviderRuntimeError) as raised:
        translate(provider, response=response, texts=texts)
    testcase.assertNotIn(sentinel, str(raised.exception))
    testcase.assertLessEqual(len(str(raised.exception)), 128)


def assert_options_envelope(
    testcase: unittest.TestCase,
    *,
    envelope: object,
    provider_id: str,
    capability_name: str,
) -> None:
    testcase.assertIsInstance(envelope, Mapping)
    if not isinstance(envelope, Mapping):
        return
    testcase.assertEqual(envelope.get("schema_id"), MODEL_PROVIDER_OPTIONS_SCHEMA_ID)
    testcase.assertEqual(envelope.get("provider_id"), provider_id)
    testcase.assertEqual(envelope.get("capability_name"), capability_name)
    options = envelope.get("options")
    testcase.assertIsInstance(options, tuple)
    if isinstance(options, tuple):
        testcase.assertTrue(1 <= len(options) <= 64)


def only_by_provider(items, provider_id: str):
    matches = tuple(item for item in items if item.provider_id == provider_id)
    if len(matches) != 1:
        raise AssertionError(f"expected one runtime item for {provider_id}, got {len(matches)}")
    return matches[0]


class RecordingRegistrationContext:
    def __init__(self) -> None:
        self.model_provider_options_calls: list[dict[str, Any]] = []

    def provide_capability(self, **kwargs) -> None:
        return None

    def declare_provider_contract(self, **kwargs) -> None:
        return None

    def declare_model_inference_authority(self, **kwargs) -> None:
        return None

    def declare_model_embedding_authority(self, **kwargs) -> None:
        return None

    def declare_model_provider_options(self, **kwargs) -> None:
        self.model_provider_options_calls.append(dict(kwargs))


class ActivatedOpenAIEmbeddingEnvironment:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
    ) -> None:
        self.app_home = app_home
        self.plugin_source_roots = plugin_source_roots


def activated_openai_embedding_environment(root: Path) -> ActivatedOpenAIEmbeddingEnvironment:
    app_home = initialized_home(str(root))
    caller_source_root = root / "plugins"
    plugin_source_roots = (caller_source_root, *PLUGIN_SOURCE_ROOTS)
    activate_openai_plugin(app_home)
    write_openai_embedding_caller(caller_source_root)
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
    connection = create_connection(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        display_name="OpenAI embedding test",
        settings={"organization_id": "org_embedding_test"},
        secret_refs={"api_key": "env:OPENAI_API_KEY"},
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    set_global_default_connection(
        home=app_home,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        connection_id=connection.connection_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    return ActivatedOpenAIEmbeddingEnvironment(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
    )


def write_openai_embedding_caller(source_root: Path) -> None:
    plugin_dir = source_root / "openai_embedding_caller"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": OPENAI_CALLER_PLUGIN_ID,
        "name": "OpenAI Embedding Caller Fixture",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {
            "provides": [],
            "requires": [MODEL_INFER_CAPABILITY_NAME, MODEL_EMBED_CAPABILITY_NAME],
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


def events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events()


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
        raise AssertionError("provider runtime must not store secrets")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("provider runtime must not update secrets")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        raise AssertionError("provider runtime must not delete secrets")


class FailOnReadVault:
    def has_secret(self, secret_ref: SecretRef) -> bool:
        raise AssertionError("embedding denial must precede secret inspection")

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        raise AssertionError("embedding denial must precede secret reads")


class FakeHTTPResponse:
    def __init__(self, payload: Mapping[str, object]) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        return False

    def read(self, amount: int = -1) -> bytes:
        return self._body if amount < 0 else self._body[:amount]


class RecordingOpenAIHTTP:
    def __init__(self, payload: Mapping[str, object]) -> None:
        self.payload = payload
        self.calls: list[dict[str, Any]] = []

    def __call__(self, request, *, timeout: int):
        self.calls.append(
            {
                "url": request.full_url,
                "timeout": timeout,
                "headers": {key.casefold(): value for key, value in request.header_items()},
                "body": json.loads(request.data.decode("utf-8")),
            }
        )
        return FakeHTTPResponse(self.payload)


class RecordingOpenAIOpener:
    def __init__(self, http: RecordingOpenAIHTTP) -> None:
        self._http = http

    def open(self, request, *, timeout: int):
        return self._http(request, timeout=timeout)


class RaisingOpenAIOpener:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def open(self, request, *, timeout: int):
        raise self._error


class FailOnOpenHTTP:
    def open(self, request, *, timeout: int):
        raise AssertionError("embedding denial must precede provider HTTP")


class TrackingHTTPError(urllib.error.HTTPError):
    def __init__(self, sentinel: str) -> None:
        super().__init__(OPENAI_EMBEDDINGS_URL, 500, sentinel, {}, None)


if __name__ == "__main__":
    unittest.main()
