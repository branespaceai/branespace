from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.operation_coordination.active_generation.binding_resolution as binding_resolution
import branespace.app.services.memory.operation_coordination.plans.currentness as memory_operation_plans
from branespace.app.services.extensions.management.settings import (
    PluginSettingsInspectResult,
    PluginSettingsSnapshotResult,
    replace_plugin_settings,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryQueryEmbeddingDependency,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID,
    MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_ID,
    MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_VERSION,
    MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    participant_materialization,
)
from branespace.app.services.memory.operation_coordination.active_generation.participant_materialization import (
    _materialize_memory_observe_participant,
    _materialize_memory_recall_participant,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    _resolve_compatible_model_embedding_operation_binding,
    resolve_model_embedding_operation_binding,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    connect_plugin_database,
    plugin_database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MemoryProviderDatabaseUnavailable,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.memory.providers.plugin import (
    ACTIVE_SCOPE_ID,
    CALLER_PLUGIN_ID,
    EMBEDDING_MODEL_ID,
    EMBEDDING_PROVIDER_ID,
    EMPTY_SCOPE_ID,
    GENERATION_PIN,
    MALFORMED_SCOPE_ID,
    MEMORY_PLUGIN_ID,
    RECALL_PROVIDER_ID,
    UNAVAILABLE_SCOPE_ID,
    _build_fixture,
    _insert_active_generation,
    _observe_selection,
    _recall_selection,
    _replace_embedding_provider_release,
)
from tests.support.substrate.home import sqlite_storage_provider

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

    def test_active_recall_and_observe_bind_stored_target_and_keep_opaque_pin(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        guarded_calls: list[tuple[str, str]] = []
        original = binding_resolution.resolve_model_embedding_operation_binding

        def resolve_after_revocation(**kwargs: Any) -> ModelEmbeddingOperationBindingContext:
            self._assert_resolver_lifetimes_revoked()
            guarded_calls.append((kwargs["provider_id"], kwargs["model_id"]))
            return original(**kwargs)

        with (
            patch.object(
                binding_resolution,
                "resolve_activated_plugin_settings_schema",
                side_effect=AssertionError("active generations must not inspect desired settings"),
            ),
            patch.object(
                binding_resolution,
                "get_plugin_settings",
                side_effect=AssertionError("active generations must not read desired settings"),
            ),
            patch.object(
                memory_operation_plans,
                "resolve_activated_plugin_settings_schema",
                side_effect=AssertionError("active generations must not inspect desired settings"),
            ),
            patch.object(
                memory_operation_plans,
                "get_plugin_settings",
                side_effect=AssertionError("active generations must not read desired settings"),
            ),
            patch.object(
                binding_resolution,
                "resolve_model_embedding_operation_binding",
                side_effect=resolve_after_revocation,
            ),
        ):
            recall = _materialize_memory_recall_participant(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                selection=_recall_selection(ACTIVE_SCOPE_ID),
                operation_nonce=OPERATION_NONCES[0],
            )
            observe = _materialize_memory_observe_participant(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                selection=_observe_selection(ACTIVE_SCOPE_ID),
                operation_nonce=OPERATION_NONCES[1],
            )

        self.assertIs(recall.pin_state, _MemoryActiveGenerationPinState.ACTIVE)
        self.assertIs(observe.pin_state, _MemoryActiveGenerationPinState.ACTIVE)
        self.assertIsNotNone(recall._active_pin)
        self.assertIsNotNone(observe._active_pin)
        assert recall._active_pin is not None
        assert observe._active_pin is not None
        self.addCleanup(recall._active_pin._revoke)
        self.addCleanup(observe._active_pin._revoke)
        self.assertEqual(
            recall._active_pin._reveal_for_same_provider_context(),
            GENERATION_PIN,
        )
        self.assertEqual(
            observe._active_pin._reveal_for_same_provider_context(),
            GENERATION_PIN,
        )

        query_embedding = recall.participant.selection.dependency.query_embedding
        document_embedding = observe.participant.selection.dependency.document_embedding
        self.assertIsNotNone(query_embedding)
        self.assertIsNotNone(document_embedding)
        assert query_embedding is not None
        assert document_embedding is not None
        self.assertEqual(query_embedding.binding, fixture.embedding_binding)
        self.assertEqual(document_embedding.binding, fixture.embedding_binding)
        self.assertEqual(
            guarded_calls,
            [
                (EMBEDDING_PROVIDER_ID, EMBEDDING_MODEL_ID),
                (EMBEDDING_PROVIDER_ID, EMBEDDING_MODEL_ID),
            ],
        )
        for materialized in (recall, observe):
            dependency = materialized.participant.selection.dependency
            self.assertIsNone(dependency.desired_embedding_settings_revision)
            self.assertEqual(
                dependency.payload["schema_id"],
                MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID,
            )
            self.assertEqual(
                dependency.payload["schema_version"],
                MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
            )
            self.assertNotIn(
                "desired_embedding_settings_revision",
                dependency.payload,
            )
            self.assertNotIn(GENERATION_PIN, repr(materialized))
            self.assertNotIn(GENERATION_PIN, str(materialized.participant.binding.payload))
        self._assert_handlers_untouched()

    def test_active_recall_preserves_legacy_vector_across_unrelated_provider_release(
        self,
    ) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        legacy_binding = fixture.embedding_binding
        pin_before = _active_generation_row(fixture)
        self.assertIsNotNone(pin_before)
        assert pin_before is not None
        self.assertEqual(pin_before[-1], legacy_binding.vector_space_digest)

        _replace_embedding_provider_release(fixture, change_included_artifact=False)
        current_runtime = load_plugin_runtime_providers(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
        )
        current_mounted_runtime = mount_plugin_runtime(
            home=fixture.app_home,
            loading_result=current_runtime,
            source_roots=(fixture.source_root,),
        )
        self.addCleanup(lambda: asyncio.run(current_mounted_runtime.stop()))
        current_binding = _resolve_current_embedding_binding(fixture, current_runtime)

        self.assertNotEqual(
            current_binding.provider_runtime_artifact_revision,
            legacy_binding.provider_runtime_artifact_revision,
        )
        self.assertNotEqual(
            current_binding.vector_space_digest,
            legacy_binding.vector_space_digest,
        )

        materialized = _materialize_memory_recall_participant(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=current_mounted_runtime,
            caller_plugin_id=CALLER_PLUGIN_ID,
            selection=_recall_selection(ACTIVE_SCOPE_ID),
            operation_nonce=OPERATION_NONCES[0],
        )

        self.assertIs(materialized.pin_state, _MemoryActiveGenerationPinState.ACTIVE)
        self.assertIsNotNone(materialized._active_pin)
        assert materialized._active_pin is not None
        self.addCleanup(materialized._active_pin._revoke)
        query_embedding = materialized.participant.selection.dependency.query_embedding
        self.assertIsNotNone(query_embedding)
        assert query_embedding is not None
        compatible_binding = query_embedding.binding
        self.assertEqual(
            compatible_binding.vector_space_digest,
            legacy_binding.vector_space_digest,
        )
        self.assertEqual(
            compatible_binding.vector_space,
            legacy_binding.vector_space,
        )
        self.assertEqual(
            compatible_binding.provider_runtime_artifact_revision,
            current_binding.provider_runtime_artifact_revision,
        )
        self.assertEqual(
            compatible_binding.provider_activated_manifest_digest,
            current_binding.provider_activated_manifest_digest,
        )
        current_provider_activation = next(
            activation
            for activation in current_runtime.activated_manifest_digests
            if activation.plugin_id == legacy_binding.provider_plugin_id
        )
        self.assertEqual(
            compatible_binding.provider_runtime_artifact_revision,
            current_provider_activation.runtime_artifact_revision,
        )
        self.assertEqual(_active_generation_row(fixture), pin_before)
        self._assert_handlers_untouched()

    def test_legacy_embedding_dependency_remains_current_across_unrelated_release(
        self,
    ) -> None:
        fixture = self.fixture
        legacy_binding = fixture.embedding_binding

        _replace_embedding_provider_release(fixture, change_included_artifact=False)
        current_runtime = load_plugin_runtime_providers(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
        )
        current_binding = _resolve_current_embedding_binding(fixture, current_runtime)
        compatible_binding = _resolve_compatible_model_embedding_operation_binding(
            home=fixture.app_home,
            runtime_snapshot=current_runtime,
            binding=current_binding,
            expected_vector_space_digest=legacy_binding.vector_space_digest,
        )
        dependency = MemoryQueryEmbeddingDependency(compatible_binding)
        owner_activation = next(
            activation
            for activation in current_runtime.activated_manifest_digests
            if activation.plugin_id == MEMORY_PLUGIN_ID
        )

        memory_operation_plans._revalidate_embedding(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            runtime_snapshot=current_runtime,
            owner_activation=owner_activation,
            dependency=dependency,
        )

        self.assertIs(dependency.binding, compatible_binding)
        self.assertEqual(compatible_binding.vector_space, legacy_binding.vector_space)
        self.assertEqual(
            compatible_binding.vector_space_digest,
            legacy_binding.vector_space_digest,
        )
        self.assertEqual(
            compatible_binding.provider_runtime_artifact_revision,
            current_binding.provider_runtime_artifact_revision,
        )
        self._assert_handlers_untouched()

    def test_active_recall_preserves_vectors_after_shared_source_edit(
        self,
    ) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        legacy_binding = fixture.embedding_binding
        pin_before = _active_generation_row(fixture)
        self.assertIsNotNone(pin_before)
        assert pin_before is not None
        self.assertEqual(pin_before[-1], legacy_binding.vector_space_digest)

        _replace_embedding_provider_release(fixture, change_included_artifact=True)
        current_runtime = load_plugin_runtime_providers(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
        )
        current_mounted_runtime = mount_plugin_runtime(
            home=fixture.app_home,
            loading_result=current_runtime,
            source_roots=(fixture.source_root,),
        )
        self.addCleanup(lambda: asyncio.run(current_mounted_runtime.stop()))
        current_binding = _resolve_current_embedding_binding(fixture, current_runtime)
        self.assertNotEqual(
            current_binding.vector_space_digest,
            legacy_binding.vector_space_digest,
        )

        participant = _materialize_memory_recall_participant(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=current_mounted_runtime,
            caller_plugin_id=CALLER_PLUGIN_ID,
            selection=_recall_selection(ACTIVE_SCOPE_ID),
            operation_nonce=OPERATION_NONCES[1],
        )
        self.addCleanup(participant._active_pin._revoke)
        self.assertEqual(
            participant.participant.selection.dependency.query_embedding.binding.vector_space_digest,
            legacy_binding.vector_space_digest,
        )
        self.assertEqual(_active_generation_row(fixture), pin_before)
        self._assert_handlers_untouched()

    def test_empty_recall_is_dependency_free_without_settings_or_model_inspection(self) -> None:
        fixture = self.fixture
        with (
            patch.object(
                binding_resolution,
                "resolve_activated_plugin_settings_schema",
                side_effect=AssertionError("empty Recall must not inspect settings schema"),
            ),
            patch.object(
                binding_resolution,
                "get_plugin_settings",
                side_effect=AssertionError("empty Recall must not read settings"),
            ),
            patch.object(
                binding_resolution,
                "resolve_model_embedding_operation_binding",
                side_effect=AssertionError("empty Recall must not inspect model options"),
            ),
            patch.object(
                memory_operation_plans,
                "resolve_activated_plugin_settings_schema",
                side_effect=AssertionError("empty Recall must not inspect settings schema"),
            ),
            patch.object(
                memory_operation_plans,
                "get_plugin_settings",
                side_effect=AssertionError("empty Recall must not read settings"),
            ),
        ):
            materialized = _materialize_memory_recall_participant(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                selection=_recall_selection(EMPTY_SCOPE_ID),
                operation_nonce=OPERATION_NONCES[2],
            )

        self.assertIs(materialized.pin_state, _MemoryActiveGenerationPinState.EMPTY)
        self.assertIsNone(materialized._active_pin)
        dependency = materialized.participant.selection.dependency
        self.assertIsNone(dependency.query_embedding)
        self.assertIsNone(dependency.desired_embedding_settings_revision)
        self.assertEqual(
            dependency.payload["schema_id"],
            MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID,
        )
        self.assertEqual(
            dependency.payload["schema_version"],
            MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
        )
        self.assertNotIn("desired_embedding_settings_revision", dependency.payload)
        self._assert_resolver_lifetimes_revoked()
        self._assert_handlers_untouched()

    def test_active_pin_is_revoked_when_later_binding_resolution_fails(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        retained_pin: Any = None

        def fail_after_pin_resolution(**kwargs: Any) -> Any:
            nonlocal retained_pin
            retained_pin = kwargs["resolved"]._active_pin
            raise RuntimeError("private binding failure")

        with (
            patch.object(
                participant_materialization,
                "_resolve_active_embedding_binding",
                side_effect=fail_after_pin_resolution,
            ),
            self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised,
        ):
            _materialize_memory_recall_participant(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                selection=_recall_selection(ACTIVE_SCOPE_ID),
                operation_nonce=OPERATION_NONCES[3],
            )

        self.assertEqual(
            str(raised.exception),
            MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
        )
        self.assertIsNotNone(retained_pin)
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
            retained_pin._reveal_for_same_provider_context()
        self._assert_resolver_lifetimes_revoked()
        self._assert_handlers_untouched()

    def test_base_exception_propagates_only_after_active_pin_revocation(self) -> None:
        fixture = self.fixture
        _insert_active_generation(fixture)
        retained_pin: Any = None

        def stop_after_pin_resolution(**kwargs: Any) -> Any:
            nonlocal retained_pin
            retained_pin = kwargs["resolved"]._active_pin
            raise _StopMaterialization

        with (
            patch.object(
                participant_materialization,
                "_resolve_active_embedding_binding",
                side_effect=stop_after_pin_resolution,
            ),
            self.assertRaises(_StopMaterialization),
        ):
            _materialize_memory_recall_participant(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                selection=_recall_selection(ACTIVE_SCOPE_ID),
                operation_nonce=OPERATION_NONCES[0],
            )

        self.assertIsNotNone(retained_pin)
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
            retained_pin._reveal_for_same_provider_context()
        self._assert_resolver_lifetimes_revoked()
        self._assert_handlers_untouched()

    def test_empty_observe_uses_exact_desired_embedding_selector_after_revocation(self) -> None:
        fixture = self.fixture
        original = binding_resolution.resolve_model_embedding_operation_binding
        original_schema_resolver = binding_resolution.resolve_activated_plugin_settings_schema
        original_settings_reader = binding_resolution.get_plugin_settings
        binding_calls: list[tuple[str, str, str]] = []

        def schema_after_revocation(**kwargs: Any) -> Any:
            self._assert_resolver_lifetimes_revoked()
            return original_schema_resolver(**kwargs)

        def settings_after_revocation(**kwargs: Any) -> Any:
            self._assert_resolver_lifetimes_revoked()
            return original_settings_reader(**kwargs)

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
                binding_resolution,
                "resolve_activated_plugin_settings_schema",
                side_effect=schema_after_revocation,
            ) as schema_resolver,
            patch.object(
                binding_resolution,
                "get_plugin_settings",
                side_effect=settings_after_revocation,
            ) as settings_reader,
            patch.object(
                binding_resolution,
                "resolve_model_embedding_operation_binding",
                side_effect=resolve_after_revocation,
            ),
        ):
            materialized = _materialize_memory_observe_participant(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                selection=_observe_selection(EMPTY_SCOPE_ID),
                operation_nonce=OPERATION_NONCES[3],
            )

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
        schema_resolver.assert_called_once()
        settings_reader.assert_called_once_with(
            home=fixture.app_home,
            plugin_id=MEMORY_PLUGIN_ID,
        )
        self._assert_handlers_untouched()

    def test_empty_observe_fails_closed_when_settings_revision_drifts_before_final_prepare(
        self,
    ) -> None:
        fixture = self.fixture
        original_prepare = participant_materialization.prepare_memory_observe_participant
        replacement_revision: str | None = None

        def prepare_after_revision_drift(**kwargs: Any) -> Any:
            nonlocal replacement_revision
            replacement = replace_plugin_settings(
                storage_provider=sqlite_storage_provider(fixture.app_home),
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                plugin_id=MEMORY_PLUGIN_ID,
                settings={
                    "embedding_target": {
                        "provider_id": EMBEDDING_PROVIDER_ID,
                        "model_id": EMBEDDING_MODEL_ID,
                    }
                },
                expected_revision=fixture.settings_revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                runtime_snapshot=fixture.runtime,
            )
            replacement_revision = replacement.revision
            return original_prepare(**kwargs)

        with (
            patch.object(
                participant_materialization,
                "prepare_memory_observe_participant",
                side_effect=prepare_after_revision_drift,
            ),
            self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised,
        ):
            _materialize_memory_observe_participant(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                selection=_observe_selection(EMPTY_SCOPE_ID),
                operation_nonce=OPERATION_NONCES[0],
            )

        self.assertIsNotNone(replacement_revision)
        self.assertNotEqual(replacement_revision, fixture.settings_revision)
        self.assertEqual(
            str(raised.exception),
            MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
        )
        self._assert_resolver_lifetimes_revoked()
        self._assert_handlers_untouched()

    def test_empty_observe_fails_closed_when_selector_drifts_before_final_prepare(
        self,
    ) -> None:
        fixture = self.fixture
        drifted_settings = PluginSettingsInspectResult(
            app_home=fixture.app_home,
            snapshot=PluginSettingsSnapshotResult(
                plugin_id=MEMORY_PLUGIN_ID,
                plugin_version="0.1.0",
                manifest_digest=next(
                    activation.manifest_digest
                    for activation in fixture.runtime.activated_manifest_digests
                    if activation.plugin_id == MEMORY_PLUGIN_ID
                ),
                revision=fixture.settings_revision,
                settings={
                    "embedding_target": {
                        "provider_id": EMBEDDING_PROVIDER_ID,
                        "model_id": "deterministic.embed.drifted.v1",
                    }
                },
                created_at="2026-07-18T00:00:00Z",
                updated_at="2026-07-18T00:00:00Z",
            ),
        )

        with (
            patch.object(
                memory_operation_plans,
                "get_plugin_settings",
                return_value=drifted_settings,
            ) as settings_reader,
            self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised,
        ):
            _materialize_memory_observe_participant(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                selection=_observe_selection(EMPTY_SCOPE_ID),
                operation_nonce=OPERATION_NONCES[1],
            )

        settings_reader.assert_called_once_with(
            home=fixture.app_home,
            plugin_id=MEMORY_PLUGIN_ID,
        )
        self.assertEqual(
            str(raised.exception),
            MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
        )
        self._assert_resolver_lifetimes_revoked()
        self._assert_handlers_untouched()

    def test_post_read_original_selection_mutation_cannot_change_final_participant(
        self,
    ) -> None:
        fixture = self.fixture
        original_selection = _recall_selection(EMPTY_SCOPE_ID)
        original_validator = binding_resolution._validate_pin_result
        mutation_scope_id = "fixture.memory.scope.caller_mutated.v1"
        mutation_dependency_id = "fixture.memory.dependencies.caller_mutated.v1"

        def validate_after_caller_mutation(raw_result: Any) -> Any:
            object.__setattr__(
                original_selection.memory_scope,
                "memory_scope_id",
                mutation_scope_id,
            )
            object.__setattr__(
                original_selection,
                "dependency_id",
                mutation_dependency_id,
            )
            object.__setattr__(original_selection, "participant_ordinal", 7)
            return original_validator(raw_result)

        with patch.object(
            binding_resolution,
            "_validate_pin_result",
            side_effect=validate_after_caller_mutation,
        ) as validator:
            materialized = _materialize_memory_recall_participant(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                selection=original_selection,
                operation_nonce=OPERATION_NONCES[2],
            )

        validator.assert_called_once()
        self.assertEqual(original_selection.memory_scope.memory_scope_id, mutation_scope_id)
        self.assertEqual(original_selection.dependency_id, mutation_dependency_id)
        self.assertEqual(original_selection.participant_ordinal, 7)
        final_selection = materialized.participant.selection
        self.assertEqual(final_selection.memory_scope.memory_scope_id, EMPTY_SCOPE_ID)
        self.assertEqual(
            final_selection.dependency.dependency_id,
            "fixture.memory.dependencies.pin_recall.v1",
        )
        self.assertEqual(final_selection.participant_ordinal, 0)
        self.assertIsNot(final_selection.memory_scope, original_selection.memory_scope)
        self._assert_resolver_lifetimes_revoked()
        self._assert_handlers_untouched()

    def test_malformed_or_unavailable_resolver_result_is_never_empty(self) -> None:
        fixture = self.fixture
        for scope_id, private_detail in (
            (MALFORMED_SCOPE_ID, "malformed"),
            (UNAVAILABLE_SCOPE_ID, "private resolver failure"),
        ):
            with (
                self.subTest(scope_id=scope_id),
                patch.object(
                    binding_resolution,
                    "resolve_activated_plugin_settings_schema",
                    side_effect=AssertionError("failed resolver must not inspect settings"),
                ),
                patch.object(
                    binding_resolution,
                    "get_plugin_settings",
                    side_effect=AssertionError("failed resolver must not read settings"),
                ),
                patch.object(
                    binding_resolution,
                    "resolve_model_embedding_operation_binding",
                    side_effect=AssertionError("failed resolver must not inspect models"),
                ),
                self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised,
            ):
                _materialize_memory_recall_participant(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    selection=_recall_selection(scope_id),
                    operation_nonce=OPERATION_NONCES[0],
                )

            self.assertEqual(
                str(raised.exception),
                MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
            )
            self.assertNotIn(private_detail, str(raised.exception))
            self._assert_resolver_lifetimes_revoked()
        self._assert_handlers_untouched()

    def _assert_resolver_lifetimes_revoked(self) -> None:
        globals_ = _memory_runtime_globals(self.fixture.runtime)
        context = globals_["RETAINED_CONTEXT"]
        database = globals_["RETAINED_DATABASE"]
        self.assertIsNotNone(context)
        self.assertIsNotNone(database)
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
            _ = context.provider_database
        with self.assertRaises(MemoryProviderDatabaseUnavailable):
            database.fetch_one(
                "SELECT generation_pin FROM active_generations WHERE memory_scope_id = ?",
                (ACTIVE_SCOPE_ID,),
            )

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


def _active_generation_row(fixture: Any) -> tuple[Any, ...] | None:
    connection = connect_plugin_database(
        plugin_database_path(fixture.app_home, plugin_id=MEMORY_PLUGIN_ID)
    )
    try:
        row = connection.execute(
            """
            SELECT generation_pin,
                   embedding_provider_id,
                   embedding_model_id,
                   vector_space_schema_id,
                   vector_space_digest
            FROM active_generations
            WHERE memory_scope_id = ?
            """.strip(),
            (ACTIVE_SCOPE_ID,),
        ).fetchone()
        return None if row is None else tuple(row)
    finally:
        connection.close()


if __name__ == "__main__":
    unittest.main()
