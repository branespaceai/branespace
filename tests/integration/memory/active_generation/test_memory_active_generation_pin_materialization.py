from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.operation_coordination.active_generation.binding_resolution as binding_resolution
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_and_mount_plugin_runtime,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_ID,
    MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_VERSION,
)
from branespace.app.services.memory.operation_coordination.active_generation.participant_materialization import (
    _materialize_memory_observe_participant,
    _materialize_memory_recall_participant,
)
from branespace.app.services.memory.operation_coordination.plans import (
    retention_dependencies,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.support.memory.providers.plugin import (
    CALLER_PLUGIN_ID,
    EMBEDDING_MODEL_ID,
    EMBEDDING_PROVIDER_ID,
    EMPTY_SCOPE_ID,
    MEMORY_PLUGIN_ID,
    RECALL_PROVIDER_ID,
    _build_fixture,
    _observe_selection,
    _recall_selection,
)

OPERATION_NONCES = (
    "10000000-0000-4000-8000-000000000001",
    "10000000-0000-4000-8000-000000000002",
    "10000000-0000-4000-8000-000000000003",
    "10000000-0000-4000-8000-000000000004",
)


class _StopMaterialization(BaseException):
    pass


class MemoryActiveGenerationPinMaterializationTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.fixture = _build_fixture(Path(temporary_directory.name))
        self.addCleanup(lambda: asyncio.run(self.fixture.mounted_runtime.stop()))
        self.addCleanup(
            lambda: self.assertFalse((self.fixture.app_home / "data" / "plugins").exists())
        )

    def _recall(self, scope_id: str, *, nonce: str, mounted=None):
        fixture = self.fixture
        return _materialize_memory_recall_participant(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=fixture.mounted_runtime if mounted is None else mounted,
            caller_plugin_id=CALLER_PLUGIN_ID,
            selection=_recall_selection(scope_id),
            operation_nonce=nonce,
        )

    def _observe(self, scope_id: str, *, nonce: str):
        fixture = self.fixture
        return _materialize_memory_observe_participant(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=fixture.mounted_runtime,
            caller_plugin_id=CALLER_PLUGIN_ID,
            selection=_observe_selection(scope_id),
            operation_nonce=nonce,
        )

    def _mount_current_runtime(self):
        mounted = load_and_mount_plugin_runtime(
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        return mounted

    def test_empty_observe_uses_exact_desired_embedding_selector_after_revocation(self) -> None:
        fixture = self.fixture
        original = binding_resolution.resolve_model_embedding_operation_binding
        read_selector = retention_dependencies._memory_model_selection_in_storage
        binding_calls: list[tuple[str, str, str]] = []

        def read_after_revocation(**kwargs: Any) -> Any:
            self._assert_resolver_lifetimes_revoked()
            self.assertEqual(kwargs["home"], fixture.app_home)
            self.assertEqual(kwargs["source_roots"], (fixture.source_root,))
            self.assertIs(kwargs["runtime_snapshot"], fixture.runtime)
            self.assertEqual(kwargs["memory_activation"].plugin_id, MEMORY_PLUGIN_ID)
            self.assertEqual(kwargs["capability_name"], "model.embed")
            kwargs["session"].require_observed_history(
                fixture.runtime._publication_metadata.history
            )
            return read_selector(**kwargs)

        def resolve_after_revocation(**kwargs: Any) -> ModelEmbeddingOperationBindingContext:
            self._assert_resolver_lifetimes_revoked()
            binding_calls.append(
                (
                    kwargs["caller_plugin_id"],
                    kwargs["provider_id"],
                    kwargs["model_id"],
                )
            )
            return original(**kwargs)

        with (
            patch.object(
                retention_dependencies,
                "_memory_model_selection_in_storage",
                side_effect=read_after_revocation,
            ) as settings_reader,
            patch.object(
                binding_resolution,
                "resolve_model_embedding_operation_binding",
                side_effect=resolve_after_revocation,
            ),
        ):
            materialized = self._observe(EMPTY_SCOPE_ID, nonce=OPERATION_NONCES[3])

        self.assertIs(materialized.pin_state, _MemoryActiveGenerationPinState.EMPTY)
        self.assertIsNone(materialized._active_pin)
        document_embedding = materialized.participant.selection.dependency.document_embedding
        dependency = materialized.participant.selection.dependency
        self.assertIsNotNone(document_embedding)
        assert document_embedding is not None
        self.assertEqual(document_embedding.binding, fixture.embedding_binding)
        self.assertEqual(
            dependency.desired_embedding_settings_revision,
            fixture.settings_revision,
        )
        self.assertEqual(
            dependency.payload["schema_id"],
            MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_ID,
        )
        self.assertEqual(
            dependency.payload["schema_version"],
            MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_VERSION,
        )
        self.assertEqual(
            dependency.payload["desired_embedding_settings_revision"],
            fixture.settings_revision,
        )
        self.assertEqual(
            binding_calls,
            [(MEMORY_PLUGIN_ID, EMBEDDING_PROVIDER_ID, EMBEDDING_MODEL_ID)],
        )
        settings_reader.assert_called_once()
        self._assert_handlers_untouched()

    def _assert_resolver_lifetimes_revoked(self) -> None:
        globals_ = _memory_runtime_globals(self.fixture.runtime)
        context = globals_["RETAINED_CONTEXT"]
        database = globals_["RETAINED_DATABASE"]
        self.assertIsNotNone(context)
        self.assertIsNotNone(database)
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
            _ = context.provider_database
        with self.assertRaises(MemoryCorpusUnavailable):
            database.snapshot()

    def _assert_handlers_untouched(self) -> None:
        self.assertFalse(self.fixture.memory_handler_log.exists())
        self.assertFalse(self.fixture.model_handler_log.exists())


def _memory_runtime_globals(runtime: PluginRuntimeLoadingResult) -> dict[str, Any]:
    reference = next(
        item
        for item in runtime.memory_active_generation_pin_resolvers
        if item.provider_id == RECALL_PROVIDER_ID
    )
    resolver = object.__getattribute__(reference, "resolver")
    while hasattr(resolver, "__wrapped__"):
        resolver = object.__getattribute__(resolver, "__wrapped__")
    return object.__getattribute__(resolver, "__globals__")


def _resolve_current_embedding_binding(
    fixture: Any,
    runtime: PluginRuntimeLoadingResult,
) -> ModelEmbeddingOperationBindingContext:
    return resolve_model_embedding_operation_binding(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=MEMORY_PLUGIN_ID,
        provider_id=EMBEDDING_PROVIDER_ID,
        model_id=EMBEDDING_MODEL_ID,
    )


if __name__ == "__main__":
    unittest.main()
