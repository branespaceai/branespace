from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory_operations.active_generation_pins as pin_coordinator
import branespace.app.services.memory_operations.plans as memory_operation_plans
from branespace.app.services.memory_operations.active_generation_pin_values import (
    MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID,
    MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
)
from branespace.app.services.memory_operations.active_generation_pins import (
    _materialize_memory_observe_participant,
    _materialize_memory_recall_participant,
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory_operations.dtos import (
    MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID,
    MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_ID,
    MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_VERSION,
    MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.model_embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.plugin_settings import (
    PluginSettingsInspectResult,
    PluginSettingsSnapshotResult,
    replace_plugin_settings,
)
from branespace.data_layer.sqlite.plugins.migrations import (
    connect_plugin_database,
    plugin_database_path,
)
from branespace.data_layer.sqlite.plugins.provider_database import (
    MemoryProviderDatabaseUnavailable,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_MODEL_ID,
    _copy_contract_steward,
    _write_provider_plugin,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_PROVIDER_ID as EMBEDDING_PROVIDER_ID,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_PROVIDER_PLUGIN_ID as EMBEDDING_PROVIDER_PLUGIN_ID,
)
from tests.plugin_settings_fixture import model_selector_schema
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_MEMORY_MANIFEST = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"

CALLER_PLUGIN_ID = "ai.branespace.fixture.memory_pin_materialization_caller"
MEMORY_PLUGIN_ID = "ai.branespace.fixture.memory_pin_materialization"
OBSERVE_PROVIDER_ID = f"{MEMORY_PLUGIN_ID}.observe"
RECALL_PROVIDER_ID = f"{MEMORY_PLUGIN_ID}.recall"

ACTIVE_SCOPE_ID = "fixture.memory.scope.active.v1"
EMPTY_SCOPE_ID = "fixture.memory.scope.empty.v1"
MALFORMED_SCOPE_ID = "fixture.memory.scope.malformed.v1"
UNAVAILABLE_SCOPE_ID = "fixture.memory.scope.unavailable.v1"
GENERATION_PIN = "fixture-private-generation-7"
OPERATION_NONCES = (
    "10000000-0000-4000-8000-000000000001",
    "10000000-0000-4000-8000-000000000002",
    "10000000-0000-4000-8000-000000000003",
    "10000000-0000-4000-8000-000000000004",
)


class _StopMaterialization(BaseException):
    pass


@dataclass(frozen=True, slots=True)
class _Fixture:
    app_home: Path
    source_root: Path
    runtime: PluginRuntimeLoadingResult
    mounted_runtime: MountedPluginRuntime
    embedding_binding: ModelEmbeddingOperationBindingContext
    settings_revision: str
    memory_handler_log: Path
    model_handler_log: Path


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
        original = pin_coordinator.resolve_model_embedding_operation_binding

        def resolve_after_revocation(**kwargs: Any) -> ModelEmbeddingOperationBindingContext:
            self._assert_resolver_lifetimes_revoked()
            guarded_calls.append((kwargs["provider_id"], kwargs["model_id"]))
            return original(**kwargs)

        with (
            patch.object(
                pin_coordinator,
                "resolve_activated_plugin_settings_schema",
                side_effect=AssertionError("active generations must not inspect desired settings"),
            ),
            patch.object(
                pin_coordinator,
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
                pin_coordinator,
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
                (EMBEDDING_PROVIDER_ID, FIXTURE_MODEL_ID),
                (EMBEDDING_PROVIDER_ID, FIXTURE_MODEL_ID),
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

    def test_empty_recall_is_dependency_free_without_settings_or_model_inspection(self) -> None:
        fixture = self.fixture
        with (
            patch.object(
                pin_coordinator,
                "resolve_activated_plugin_settings_schema",
                side_effect=AssertionError("empty Recall must not inspect settings schema"),
            ),
            patch.object(
                pin_coordinator,
                "get_plugin_settings",
                side_effect=AssertionError("empty Recall must not read settings"),
            ),
            patch.object(
                pin_coordinator,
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
                pin_coordinator,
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
                pin_coordinator,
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
        original = pin_coordinator.resolve_model_embedding_operation_binding
        original_schema_resolver = pin_coordinator.resolve_activated_plugin_settings_schema
        original_settings_reader = pin_coordinator.get_plugin_settings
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
                pin_coordinator,
                "resolve_activated_plugin_settings_schema",
                side_effect=schema_after_revocation,
            ) as schema_resolver,
            patch.object(
                pin_coordinator,
                "get_plugin_settings",
                side_effect=settings_after_revocation,
            ) as settings_reader,
            patch.object(
                pin_coordinator,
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
            [(MEMORY_PLUGIN_ID, EMBEDDING_PROVIDER_ID, FIXTURE_MODEL_ID)],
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
        original_prepare = pin_coordinator.prepare_memory_observe_participant
        replacement_revision: str | None = None

        def prepare_after_revision_drift(**kwargs: Any) -> Any:
            nonlocal replacement_revision
            replacement = replace_plugin_settings(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                plugin_id=MEMORY_PLUGIN_ID,
                settings={
                    "embedding_target": {
                        "provider_id": EMBEDDING_PROVIDER_ID,
                        "model_id": FIXTURE_MODEL_ID,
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
                pin_coordinator,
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
        original_validator = pin_coordinator._validate_pin_result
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
            pin_coordinator,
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
                    pin_coordinator,
                    "resolve_activated_plugin_settings_schema",
                    side_effect=AssertionError("failed resolver must not inspect settings"),
                ),
                patch.object(
                    pin_coordinator,
                    "get_plugin_settings",
                    side_effect=AssertionError("failed resolver must not read settings"),
                ),
                patch.object(
                    pin_coordinator,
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


def _build_fixture(root: Path) -> _Fixture:
    app_home = initialized_home(root)
    source_root = root / "plugins"
    source_root.mkdir(parents=True, exist_ok=True)
    memory_steward_dir = source_root / "core.memory"
    memory_steward_dir.mkdir()
    shutil.copy2(CORE_MEMORY_MANIFEST, memory_steward_dir / "plugin.json")
    _copy_contract_steward(source_root)
    for steward_dir in (memory_steward_dir, source_root / "core.models"):
        steward_manifest = json.loads((steward_dir / "plugin.json").read_text(encoding="utf-8"))
        if (
            steward_manifest["entrypoints"] != {}
            or steward_manifest.get(
                "runtime_artifacts",
                [],
            )
            != []
        ):
            raise AssertionError("contract steward fixture must remain source-only")

    memory_handler_log = root / "memory-handlers.log"
    model_handler_log = root / "model-handler.log"
    _write_memory_provider(source_root, handler_log=memory_handler_log)
    _write_caller(source_root)
    _write_provider_plugin(
        source_root,
        provider_call_log_path=model_handler_log,
        behavior="valid",
    )

    for plugin_id in (
        EMBEDDING_PROVIDER_PLUGIN_ID,
        MEMORY_PLUGIN_ID,
        CALLER_PLUGIN_ID,
    ):
        install_enable_activate_plugin(app_home, plugin_id, source_root)

    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    activated_plugin_ids = {
        activation.plugin_id for activation in runtime.activated_manifest_digests
    }
    if activated_plugin_ids & {
        MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    }:
        raise AssertionError("source-only contract steward acquired lifecycle authority")
    settings_snapshot = replace_plugin_settings(
        home=app_home,
        plugin_source_roots=(source_root,),
        plugin_id=MEMORY_PLUGIN_ID,
        settings={
            "embedding_target": {
                "provider_id": EMBEDDING_PROVIDER_ID,
                "model_id": FIXTURE_MODEL_ID,
            }
        },
        expected_revision=None,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        runtime_snapshot=runtime,
    )
    mounted_runtime = mount_plugin_runtime(
        home=app_home,
        loading_result=runtime,
        source_roots=(source_root,),
    )
    embedding_binding = resolve_model_embedding_operation_binding(
        home=app_home,
        plugin_source_roots=(source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=MEMORY_PLUGIN_ID,
        provider_id=EMBEDDING_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
    )
    return _Fixture(
        app_home=app_home,
        source_root=source_root,
        runtime=runtime,
        mounted_runtime=mounted_runtime,
        embedding_binding=embedding_binding,
        settings_revision=settings_snapshot.revision,
        memory_handler_log=memory_handler_log,
        model_handler_log=model_handler_log,
    )


def _write_memory_provider(source_root: Path, *, handler_log: Path) -> None:
    plugin_dir = source_root / "memory_pin_materialization"
    plugin_dir.mkdir()
    migration_dir = plugin_dir / "migrations"
    migration_dir.mkdir()
    (migration_dir / "001_active_generations.sql").write_text(
        """
        CREATE TABLE active_generations (
            memory_scope_id TEXT PRIMARY KEY NOT NULL,
            generation_pin TEXT NOT NULL,
            embedding_provider_id TEXT NOT NULL,
            embedding_model_id TEXT NOT NULL,
            vector_space_schema_id TEXT NOT NULL,
            vector_space_digest TEXT NOT NULL
        );
        """.strip(),
        encoding="utf-8",
    )
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=MEMORY_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    _memory_provision(MEMORY_OBSERVE_CAPABILITY_NAME),
                    _memory_provision(MEMORY_RECALL_CAPABILITY_NAME),
                ],
                "requires": [MODEL_EMBED_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MODEL_EMBED_CAPABILITY_NAME,
                        "accepts": [_model_embed_contract_reference()],
                    }
                ],
            },
            migrations=["migrations/001_active_generations.sql"],
            runtime_artifacts=["runtime.py"],
            settings_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "embedding_target": model_selector_schema(MODEL_EMBED_CAPABILITY_NAME)
                },
                "required": ["embedding_target"],
            },
        ),
    )
    (plugin_dir / "runtime.py").write_text(
        _memory_runtime_source(handler_log),
        encoding="utf-8",
    )


def _write_caller(source_root: Path) -> None:
    plugin_dir = source_root / "memory_pin_materialization_caller"
    plugin_dir.mkdir()
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=CALLER_PLUGIN_ID,
            plugin_type="feature",
            entrypoints={},
            capabilities={
                "provides": [],
                "requires": [
                    MEMORY_OBSERVE_CAPABILITY_NAME,
                    MEMORY_RECALL_CAPABILITY_NAME,
                ],
                "contract_requirements": [
                    {
                        "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                        "accepts": [_memory_contract_reference("observe")],
                    },
                    {
                        "name": MEMORY_RECALL_CAPABILITY_NAME,
                        "accepts": [_memory_contract_reference("recall")],
                    },
                ],
            },
        ),
    )


def _memory_runtime_source(handler_log: Path) -> str:
    return f'''from __future__ import annotations

HANDLER_LOG = {str(handler_log)!r}
RETAINED_CONTEXT = None
RETAINED_DATABASE = None


def handle_observe(_request, _context):
    with open(HANDLER_LOG, "a", encoding="utf-8") as stream:
        stream.write("observe handler called\\n")
    raise AssertionError("semantic Memory handler must not run during materialization")


def handle_recall(_request, _context):
    with open(HANDLER_LOG, "a", encoding="utf-8") as stream:
        stream.write("recall handler called\\n")
    raise AssertionError("semantic Memory handler must not run during materialization")


def _resolve_pin(query, context):
    global RETAINED_CONTEXT, RETAINED_DATABASE
    database = context.provider_database
    RETAINED_CONTEXT = context
    RETAINED_DATABASE = database
    row = database.fetch_one(
        """
        SELECT generation_pin,
               embedding_provider_id,
               embedding_model_id,
               vector_space_schema_id,
               vector_space_digest
        FROM active_generations
        WHERE memory_scope_id = ?
        """.strip(),
        (query.memory_scope_id,),
    )
    if query.memory_scope_id == {MALFORMED_SCOPE_ID!r}:
        return {{"schema_id": {MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r}, "state": "empty"}}
    if query.memory_scope_id == {UNAVAILABLE_SCOPE_ID!r}:
        raise RuntimeError("private resolver failure")
    if row is None:
        return {{
            "schema_id": {MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r},
            "state": "empty",
            "generation_pin": None,
            "embedding_provider_id": None,
            "embedding_model_id": None,
            "vector_space_schema_id": None,
            "vector_space_digest": None,
        }}
    return {{
        "schema_id": {MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r},
        "state": "active",
        "generation_pin": row[0],
        "embedding_provider_id": row[1],
        "embedding_model_id": row[2],
        "vector_space_schema_id": row[3],
        "vector_space_digest": row[4],
    }}


def resolve_observe_pin(query, context):
    return _resolve_pin(query, context)


def resolve_recall_pin(query, context):
    return _resolve_pin(query, context)


def register(context):
    context.provide_capability(
        provider_id={OBSERVE_PROVIDER_ID!r},
        capability_name={MEMORY_OBSERVE_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_observe,
    )
    context.declare_provider_contract(
        provider_id={OBSERVE_PROVIDER_ID!r},
        steward_plugin_id={MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_OBSERVE_CONTRACT_ID!r},
        contract_digest={MEMORY_OBSERVE_CONTRACT_DIGEST!r},
    )
    context.declare_memory_active_generation_pin_resolver(
        provider_id={OBSERVE_PROVIDER_ID!r},
        resolver=resolve_observe_pin,
    )
    context.provide_capability(
        provider_id={RECALL_PROVIDER_ID!r},
        capability_name={MEMORY_RECALL_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_recall,
    )
    context.declare_provider_contract(
        provider_id={RECALL_PROVIDER_ID!r},
        steward_plugin_id={MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_RECALL_CONTRACT_ID!r},
        contract_digest={MEMORY_RECALL_CONTRACT_DIGEST!r},
    )
    context.declare_memory_active_generation_pin_resolver(
        provider_id={RECALL_PROVIDER_ID!r},
        resolver=resolve_recall_pin,
    )
'''


def _insert_active_generation(fixture: _Fixture) -> None:
    connection = connect_plugin_database(
        plugin_database_path(fixture.app_home, plugin_id=MEMORY_PLUGIN_ID)
    )
    try:
        connection.execute(
            """
            INSERT INTO active_generations (
                memory_scope_id,
                generation_pin,
                embedding_provider_id,
                embedding_model_id,
                vector_space_schema_id,
                vector_space_digest
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                ACTIVE_SCOPE_ID,
                GENERATION_PIN,
                EMBEDDING_PROVIDER_ID,
                FIXTURE_MODEL_ID,
                MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                fixture.embedding_binding.vector_space_digest,
            ),
        )
    finally:
        connection.close()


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


def _recall_selection(scope_id: str) -> _MemoryRecallPrebindingSelection:
    profiles = _profiles(scope_id)
    return _MemoryRecallPrebindingSelection(
        provider_id=RECALL_PROVIDER_ID,
        participant_ordinal=0,
        participant_required=True,
        memory_scope=profiles[0],
        recipient=profiles[1],
        downstream_flow=profiles[2],
        policy=profiles[3],
        limits=profiles[4],
        dependency_id="fixture.memory.dependencies.pin_recall.v1",
    )


def _observe_selection(scope_id: str) -> _MemoryObservePrebindingSelection:
    profiles = _profiles(scope_id)
    return _MemoryObservePrebindingSelection(
        provider_id=OBSERVE_PROVIDER_ID,
        participant_ordinal=1,
        participant_required=False,
        memory_scope=profiles[0],
        recipient=profiles[1],
        downstream_flow=profiles[2],
        policy=profiles[3],
        limits=profiles[4],
        dependency_id="fixture.memory.dependencies.pin_observe.v1",
    )


def _profiles(
    scope_id: str,
) -> tuple[
    MemoryScopeProfile,
    MemoryRecipientProfile,
    MemoryDownstreamFlowProfile,
    MemoryPolicyProfile,
    MemoryLimitsProfile,
]:
    return (
        MemoryScopeProfile(scope_id),
        MemoryRecipientProfile("fixture.memory.recipient.agent.v1"),
        MemoryDownstreamFlowProfile("fixture.memory.flow.agent_model.v1"),
        MemoryPolicyProfile("fixture.memory.policy.local_first.v1"),
        MemoryLimitsProfile("fixture.memory.limits.default.v1"),
    )


def _memory_provision(capability_name: str) -> dict[str, Any]:
    operation = "observe" if capability_name == MEMORY_OBSERVE_CAPABILITY_NAME else "recall"
    return {
        "name": capability_name,
        "risk_class": "high",
        "contract_references": [_memory_contract_reference(operation)],
    }


def _memory_contract_reference(operation: str) -> dict[str, str]:
    if operation == "observe":
        return {
            "steward_plugin_id": MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
            "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
        }
    return {
        "steward_plugin_id": MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MEMORY_RECALL_CONTRACT_ID,
        "contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
    }


def _model_embed_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_EMBED_CONTRACT_ID,
        "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
    }


def _base_manifest(
    *,
    plugin_id: str,
    plugin_type: str,
    entrypoints: dict[str, str],
    capabilities: dict[str, Any],
    migrations: list[str] | None = None,
    runtime_artifacts: list[str] | None = None,
    settings_schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": plugin_type,
        "entrypoints": entrypoints,
        "capabilities": capabilities,
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [] if migrations is None else migrations,
        "settings_schema": {} if settings_schema is None else settings_schema,
    }
    if runtime_artifacts is not None:
        payload["runtime_artifacts"] = runtime_artifacts
    return payload


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
