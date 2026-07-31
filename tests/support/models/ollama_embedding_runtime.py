from __future__ import annotations

import importlib.util
import json
import unittest
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from branespace.app.services.connections import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.plugin_management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    ModelEmbeddingRequest,
    ModelEmbeddingVectorSpace,
)
from tests.support.connections.fixtures import PLUGIN_SOURCE_ROOTS, initialized_home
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
from tools.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

OLLAMA_PLUGIN_DIRECTORY = PROJECT_ROOT / "plugins" / "provider.ollama"

OLLAMA_MANIFEST_PATH = OLLAMA_PLUGIN_DIRECTORY / "plugin.json"

OLLAMA_PROVIDER_MODULE_PATH = OLLAMA_PLUGIN_DIRECTORY / "ollama_provider.py"

OLLAMA_INFERENCE_PROVIDER_ID = "ai.branespace.provider.ollama.local"

OLLAMA_INFERENCE_MODEL_ID = "qwen3:0.6b"

OLLAMA_EMBEDDING_PREPROCESSING_ID = "ollama.embedding.raw_text.v1"

OLLAMA_EMBEDDING_TIMEOUT_SECONDS = 120

OLLAMA_DEFAULT_BASE_URL = "http://localhost:11434/api"

OLLAMA_CALLER_PLUGIN_ID = "ai.branespace.fixture.ollama_embedding_caller"

MODEL_PROVIDER_OPTIONS_SCHEMA_ID = "model.provider_options.v1"

DIGEST_B = "b" * 64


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
