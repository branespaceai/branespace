from __future__ import annotations

import asyncio
import json
import struct
import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event, Thread
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.operation_coordination.active_generation.profile_participant_admission as pins
import branespace.app.services.memory.revectorizations.execution.reacquisition as reacquisition
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.extensions.runtime import (
    PluginRuntimeOperationScope,
    ProviderHandlerReference,
)
from branespace.app.services.memory.provider_databases.commands import (
    _open_memory_provider_database,
)
from branespace.app.services.memory.provider_databases.queries import (
    _resolve_current_memory_provider_database_evidence,
)
from branespace.app.services.memory.provider_databases.rebuild_binding import (
    MemoryRebuildOperationBinding,
)
from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _acquire_memory_revectorization_job,
    _MemoryRevectorizationJobAcquisition,
    _MemoryRevectorizationJobAcquisitionLane,
    _MemoryRevectorizationJobAcquisitionResultState,
)
from branespace.app.services.memory.revectorizations.execution.reacquisition import (
    _MemoryRevectorizationReacquisitionUnavailable,
    _reacquire_memory_revectorization_provider_attempt,
)
from branespace.app.services.memory.revectorizations.provider.context import (
    _MemoryRevectorizationActiveGenerationRole,
    _MemoryRevectorizationProviderContextPhase,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryRevectorizationProviderContextPinReadPurpose,
)
from branespace.kernel.domain.memory.memory_operations import MemoryRevectorizeRequest
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from tests.integration.memory.provider_database.test_selected_corpus import MemoryCorpusContract
from tests.support.memory.revectorization import start as fixture_source
from tests.support.memory.revectorization.start import (
    GENERATION_PIN,
    MEMORY_PLUGIN_ID,
    MEMORY_PROVIDER_ID,
    MEMORY_SCOPE_ID,
    SOURCE_MODEL_ID,
    SOURCE_PROVIDER_ID,
    _build_fixture,
    _cli_start,
    _patched_target,
    _pin_read_count,
    _revoke_target_grant,
    _settings_document,
)
from tests.support.substrate.home import sqlite_storage_provider

_TRANSITION_TIME = "2026-07-18T12:00:00Z"
_FOREIGN_PROVIDER_ID = "fixture.foreign.embedding.provider"
_FOREIGN_MODEL_ID = "fixture.foreign.embedding.model.v1"
_FOREIGN_VECTOR_DIGEST = "sha256:" + "f" * 64


class MemoryRevectorizationReacquisitionTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        original_source = fixture_source._memory_runtime_source
        original_write = fixture_source._write_memory_provider

        def selected_source(**kwargs):
            text = original_source(**kwargs)
            start = text.index("    row = context.provider_database.fetch_one(")
            end = text.index("    if row is None:", start)
            return (
                text[:start]
                + (
                    "    generation = context.provider_database.snapshot().generation\n"
                    "    row = None if generation is None else (\n"
                    "        generation.generation_pin, generation.vector_space.payload['provider_id'],\n"
                    "        generation.vector_space.model_id, generation.vector_space.payload['schema_id'],\n"
                    "        generation.vector_space.digest,\n"
                    "    )\n"
                )
                + text[end:]
            )

        def selected_provider(source_root, **kwargs):
            original_write(source_root, **kwargs)
            # Locate the declared fixture before removing its obsolete migration.
            paths = [
                path
                for path in source_root.glob("*/plugin.json")
                if json.loads(path.read_text())["id"] == MEMORY_PLUGIN_ID
            ]
            self.assertEqual(len(paths), 1)
            path = paths[0]
            manifest = json.loads(path.read_text())
            manifest["migrations"] = []
            path.write_text(json.dumps(manifest))

        with (
            patch.object(fixture_source, "_memory_runtime_source", side_effect=selected_source),
            patch.object(fixture_source, "_write_memory_provider", side_effect=selected_provider),
        ):
            self.fixture = _build_fixture(Path(temporary_directory.name))
        self.addCleanup(lambda: asyncio.run(self.fixture.mounted_runtime.stop()))
        self.provider = self.fixture.storage_provider
        self.owner = MemoryCorpusOwner(MEMORY_PLUGIN_ID, MEMORY_SCOPE_ID)
        facts = MemoryCorpusContract.facts(self, owner=self.owner, count=1)
        space = ModelEmbeddingVectorSpace.from_payload(
            {
                **facts[2].vector_space.payload,
                "provider_id": SOURCE_PROVIDER_ID,
                "model_id": SOURCE_MODEL_ID,
            }
        )
        self.generation = replace(facts[2], generation_pin=GENERATION_PIN, vector_space=space)
        MemoryCorpusContract.publish(self, (facts[0], facts[1], self.generation, facts[3]))
        with _patched_target(self.fixture):
            started = _cli_start(self.fixture)
        self.assertEqual(started.result_state, "queued")
        assert started.job_id is not None
        self.job_id = started.job_id
        self.assertEqual(_pin_read_count(self.fixture), 1)

    def test_active_source_maps_only_to_build_with_one_document_child(self) -> None:
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        with self._patched_current_target():
            attempt = self._reacquire(acquisition)

        self.assertIs(attempt.phase, _MemoryRevectorizationProviderContextPhase.BUILD)
        self.assertIs(
            attempt.active_generation_role,
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE,
        )
        self.assertIsNotNone(attempt.document_embedding_child)
        self.assertEqual(attempt.binding.digest, acquisition.binding.digest)
        self.assertEqual(attempt.authority_scope.digest, acquisition.authority_scope.digest)
        pin = attempt._claim_active_generation_pin()
        self.assertEqual(pin._reveal_for_same_provider_context(), GENERATION_PIN)
        pin._revoke()
        with self.assertRaises(_MemoryRevectorizationReacquisitionUnavailable):
            attempt._claim_active_generation_pin()
        self.assertNotIn(self.job_id, repr(attempt))
        self.assertNotIn(GENERATION_PIN, repr(attempt))
        self.assertEqual(_pin_read_count(self.fixture), 2)

    def test_cancel_requested_source_maps_only_to_cancel_reconciliation(self) -> None:
        acquisition = self._acquire(
            _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION
        )

        with self._patched_current_target():
            attempt = self._reacquire(acquisition)

        self.assertIs(
            attempt.phase,
            _MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION,
        )
        self.assertIs(
            attempt.active_generation_role,
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE,
        )
        self.assertIsNone(attempt.document_embedding_child)
        attempt._revoke()

    def test_cutover_reserved_source_maps_only_to_cutover_reconciliation(self) -> None:
        acquisition = self._acquire(
            _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
        )

        with self._patched_current_target():
            attempt = self._reacquire(acquisition)

        self.assertIs(
            attempt.phase,
            _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION,
        )
        self.assertIs(
            attempt.active_generation_role,
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE,
        )
        self.assertIsNone(attempt.document_embedding_child)
        attempt._revoke()

    def test_cutover_reserved_target_maps_only_to_promotion_reconciliation(self) -> None:
        self._set_active_generation(target=True)
        acquisition = self._acquire(
            _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
        )

        with self._patched_current_target():
            attempt = self._reacquire(acquisition)

        self.assertIs(
            attempt.phase,
            _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION,
        )
        self.assertIs(
            attempt.active_generation_role,
            _MemoryRevectorizationActiveGenerationRole.TARGET_ACTIVE,
        )
        self.assertIsNone(attempt.document_embedding_child)
        attempt._revoke()

    def test_each_acquired_context_has_one_fresh_job_authority_pin_seal(self) -> None:
        bindings = []
        original_prepare = pins._prepare_memory_revectorization_active_generation_pin_database

        def capture_prepare(**kwargs: Any):
            prepared = original_prepare(**kwargs)
            bindings.append(prepared.binding)
            return prepared

        with (
            patch.object(
                pins,
                "_prepare_memory_revectorization_active_generation_pin_database",
                side_effect=capture_prepare,
            ),
            self._patched_current_target(),
        ):
            first_acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
            first = self._reacquire(first_acquisition)
            first._revoke()
            second_acquisition = self._acquire(
                _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH
            )
            second = self._reacquire(second_acquisition)
            second._revoke()

        self.assertEqual(len(bindings), 2)
        self.assertNotEqual(bindings[0].operation_nonce, bindings[1].operation_nonce)
        self.assertEqual(_pin_read_count(self.fixture), 3)
        for binding, acquisition in zip(
            bindings,
            (first_acquisition, second_acquisition),
            strict=True,
        ):
            purpose = binding.read_purpose
            self.assertIs(type(purpose), MemoryRevectorizationProviderContextPinReadPurpose)
            self.assertEqual(purpose.job_id, self.job_id)
            self.assertEqual(
                purpose.job_authorization_digest,
                acquisition.authorization_record.authorization_digest,
            )
            self.assertEqual(
                purpose.acquisition_generation,
                acquisition.acquisition_generation,
            )

    def test_empty_active_generation_fails_closed_after_the_one_read(self) -> None:
        self._delete_active_generation()
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        with self._patched_current_target():
            self._assert_unavailable(acquisition)

        self.assertEqual(_pin_read_count(self.fixture), 2)

    def test_foreign_active_generation_fails_closed_after_the_one_read(self) -> None:
        self._set_active_generation(foreign=True)
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        with self._patched_current_target():
            self._assert_unavailable(acquisition)

        self.assertEqual(_pin_read_count(self.fixture), 2)

    def test_target_is_rejected_under_active_lane(self) -> None:
        self._set_active_generation(target=True)
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        with self._patched_current_target():
            self._assert_unavailable(acquisition)

    def test_target_is_rejected_under_cancel_requested_lane(self) -> None:
        self._set_active_generation(target=True)
        acquisition = self._acquire(
            _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION
        )

        with self._patched_current_target():
            self._assert_unavailable(acquisition)

    def test_settings_then_eligibility_then_only_target_binding_are_ordered(self) -> None:
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        events: list[str] = []
        original_desired_target = reacquisition._resolve_desired_target

        def desired_target(**kwargs: Any):
            events.append("settings")
            return original_desired_target(**kwargs)

        def eligibility(**_kwargs: Any):
            events.append("eligibility")
            return self.fixture.eligibility

        def target_binding(**kwargs: Any):
            self.assertNotEqual(kwargs["provider_id"], SOURCE_PROVIDER_ID)
            self.assertEqual(kwargs["provider_id"], self.fixture.target_binding.provider_id)
            events.append("binding")
            return self.fixture.target_binding

        with (
            patch.object(
                reacquisition,
                "_resolve_desired_target",
                side_effect=desired_target,
            ),
            patch.object(
                reacquisition,
                "_inspect_memory_revectorization_target_eligibility",
                side_effect=eligibility,
            ),
            patch.object(
                reacquisition,
                "resolve_model_embedding_operation_binding",
                side_effect=target_binding,
            ) as resolver,
        ):
            attempt = self._reacquire(acquisition)

        self.assertEqual(events, ["settings", "eligibility", "binding"])
        resolver.assert_called_once()
        attempt._revoke()

    def test_settings_revision_drift_stops_before_target_inspection(self) -> None:
        replace_plugin_settings(
            storage_provider=sqlite_storage_provider(self.fixture.app_home),
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            plugin_id=MEMORY_PLUGIN_ID,
            settings=_settings_document(),
            expected_revision=self.fixture.settings_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            runtime_snapshot=self.fixture.runtime,
        )
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        with patch.object(
            reacquisition,
            "_inspect_memory_revectorization_target_eligibility",
        ) as eligibility:
            self._assert_unavailable(acquisition)

        eligibility.assert_not_called()

    def test_settings_content_drift_at_same_revision_stops_before_inspection(self) -> None:
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            store = SQLitePluginSettingsStore(connection)
            current = store.get(plugin_id=MEMORY_PLUGIN_ID)
            assert current is not None
            store.upsert(
                plugin_id=MEMORY_PLUGIN_ID,
                plugin_version=current.plugin_version,
                manifest_digest=current.manifest_digest,
                revision=current.revision,
                settings={
                    "embedding_target": {
                        "provider_id": _FOREIGN_PROVIDER_ID,
                        "model_id": _FOREIGN_MODEL_ID,
                    }
                },
            )
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        with patch.object(
            reacquisition,
            "_inspect_memory_revectorization_target_eligibility",
        ) as eligibility:
            self._assert_unavailable(acquisition)

        eligibility.assert_not_called()

    def test_memory_provider_artifact_drift_stops_before_pin_read(self) -> None:
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        current = _resolve_current_memory_provider_database_evidence(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            provider_id=MEMORY_PROVIDER_ID,
            capability_name="memory.revectorize",
        )
        drifted = replace(current, runtime_artifact_revision=_FOREIGN_VECTOR_DIGEST)

        with patch.object(
            reacquisition,
            "_resolve_current_memory_provider_database_evidence",
            return_value=drifted,
        ):
            self._assert_unavailable(acquisition)

        self.assertEqual(_pin_read_count(self.fixture), 1)

    def test_target_provider_model_and_connection_drift_stop_before_binding(self) -> None:
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        drifts = (
            replace(self.fixture.eligibility, provider_id=_FOREIGN_PROVIDER_ID),
            replace(self.fixture.eligibility, model_id=_FOREIGN_MODEL_ID),
            replace(
                self.fixture.eligibility,
                connection_type_digest=_FOREIGN_VECTOR_DIGEST,
            ),
        )
        for eligibility in drifts:
            with self.subTest(eligibility=repr(eligibility)):
                with (
                    patch.object(
                        reacquisition,
                        "_inspect_memory_revectorization_target_eligibility",
                        return_value=eligibility,
                    ),
                    patch.object(
                        reacquisition,
                        "resolve_model_embedding_operation_binding",
                    ) as binding,
                ):
                    self._assert_unavailable(acquisition)
                binding.assert_not_called()

    def test_target_artifact_and_vector_space_drift_fail_after_target_binding(self) -> None:
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        vector_payload = dict(self.fixture.target_binding.vector_space.payload)
        vector_payload["dimensions"] += 1
        vector_drift = replace(
            self.fixture.target_binding,
            vector_space=ModelEmbeddingVectorSpace.from_payload(vector_payload),
        )
        artifact_drift = replace(
            self.fixture.target_binding,
            provider_activated_manifest_digest=_FOREIGN_VECTOR_DIGEST,
        )

        for target_binding in (vector_drift, artifact_drift):
            with (
                self.subTest(target_binding=repr(target_binding)),
                self._patched_current_target(target_binding=target_binding),
            ):
                self._assert_unavailable(acquisition)

    def test_child_grant_revocation_blocks_reacquisition(self) -> None:
        _revoke_target_grant(self.fixture)
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        with self._patched_current_target():
            self._assert_unavailable(acquisition)

    def test_tampered_acquisition_binding_and_wrong_mounted_identity_fail_before_read(
        self,
    ) -> None:
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        with self.assertRaisesRegex(
            _MemoryRevectorizationReacquisitionUnavailable,
            "^Memory revectorization reacquisition unavailable\\.$",
        ):
            _reacquire_memory_revectorization_provider_attempt(
                app_home=self.fixture.app_home,
                plugin_source_roots=(self.fixture.source_root / "foreign",),
                mounted_runtime=self.fixture.mounted_runtime,
                acquisition=acquisition,
            )
        object.__setattr__(acquisition.binding, "digest", _FOREIGN_VECTOR_DIGEST)
        self._assert_unavailable(acquisition)
        self.assertEqual(_pin_read_count(self.fixture), 1)

    def test_tampered_acquisition_authority_scope_fails_before_pin_read(self) -> None:
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        object.__setattr__(acquisition.authority_scope, "digest", _FOREIGN_VECTOR_DIGEST)

        self._assert_unavailable(acquisition)

        self.assertEqual(_pin_read_count(self.fixture), 1)

    def test_certified_handler_invocation_uses_the_exact_open_database_operation(
        self,
    ) -> None:
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        with self._patched_current_target():
            attempt = self._reacquire(acquisition)
        operation = _open_memory_provider_database(
            attempt.prepared_database, corpus_binding=MemoryRebuildOperationBinding(attempt)
        )
        invocation_exits: list[str] = []

        with (
            operation,
            self.assertRaisesRegex(
                AssertionError,
                "^START admission must not invoke the Memory provider$",
            ),
        ):
            attempt.handler_certificate._invoke_certified(
                database_operation=operation,
                request=MemoryRevectorizeRequest.from_payload({"schema_version": 1}),
                provider_context=operation.provider_context,
                on_handler_return=lambda: invocation_exits.append("interrupted"),
            )

        self.assertEqual(self._memory_handler_call_count(), 1)
        self.assertEqual(invocation_exits, ["interrupted"])
        attempt._revoke()

    def test_certified_handler_invocation_rejects_another_prepared_database(self) -> None:
        first_acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        with self._patched_current_target():
            first = self._reacquire(first_acquisition)
        second_acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        with self._patched_current_target():
            second = self._reacquire(second_acquisition)
        operation = _open_memory_provider_database(
            first.prepared_database, corpus_binding=MemoryRebuildOperationBinding(first)
        )

        with (
            operation,
            self.assertRaisesRegex(
                _MemoryRevectorizationReacquisitionUnavailable,
                "^Memory revectorization reacquisition unavailable\\.$",
            ),
        ):
            second.handler_certificate._invoke_certified(
                database_operation=operation,
                request=MemoryRevectorizeRequest.from_payload({"schema_version": 1}),
                provider_context=operation.provider_context,
                on_handler_return=lambda: None,
            )

        self.assertEqual(self._memory_handler_call_count(), 0)
        first._revoke()
        second._revoke()

    def test_runtime_stop_before_certified_invocation_denies_the_handler(self) -> None:
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        with self._patched_current_target():
            attempt = self._reacquire(acquisition)
        operation = _open_memory_provider_database(
            attempt.prepared_database, corpus_binding=MemoryRebuildOperationBinding(attempt)
        )

        with operation:
            provider_context = operation.provider_context
            asyncio.run(self.fixture.mounted_runtime.stop())
            with self.assertRaisesRegex(
                _MemoryRevectorizationReacquisitionUnavailable,
                "^Memory revectorization reacquisition unavailable\\.$",
            ):
                attempt.handler_certificate._invoke_certified(
                    database_operation=operation,
                    request=MemoryRevectorizeRequest.from_payload({"schema_version": 1}),
                    provider_context=provider_context,
                    on_handler_return=lambda: None,
                )

        self.assertEqual(self._memory_handler_call_count(), 0)
        attempt._revoke()

    def test_runtime_stop_between_recertification_and_call_cannot_overtake_handler(
        self,
    ) -> None:
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        with self._patched_current_target():
            attempt = self._reacquire(acquisition)
        operation = _open_memory_provider_database(
            attempt.prepared_database, corpus_binding=MemoryRebuildOperationBinding(attempt)
        )
        recertified = Barrier(2)
        release_recertification = Barrier(2)
        stop_reached_scope = Barrier(2)
        first_scope_revoke = Event()
        worker_errors: list[BaseException] = []
        handler_counts_at_stop_return: list[int] = []
        original_exact_handler = reacquisition._exact_memory_revectorization_handler
        original_scope_revoke = PluginRuntimeOperationScope.revoke

        def blocked_exact_handler(*args: Any, **kwargs: Any):
            handler = original_exact_handler(*args, **kwargs)
            recertified.wait()
            release_recertification.wait()
            return handler

        def invoke_handler(provider_context: object) -> None:
            try:
                attempt.handler_certificate._invoke_certified(
                    database_operation=operation,
                    request=MemoryRevectorizeRequest.from_payload({"schema_version": 1}),
                    provider_context=provider_context,
                    on_handler_return=lambda: None,
                )
            except BaseException as exc:
                worker_errors.append(exc)

        with operation:
            provider_context = operation.provider_context
            with patch.object(
                reacquisition,
                "_exact_memory_revectorization_handler",
                side_effect=blocked_exact_handler,
            ):
                worker = Thread(target=invoke_handler, args=(provider_context,))
                worker.start()
                recertified.wait()
                scope = operation._runtime_scope
                self.assertIs(type(scope), PluginRuntimeOperationScope)
                assert scope is not None
                scope_lock_was_free = scope._lock.acquire(blocking=False)
                if scope_lock_was_free:
                    scope._lock.release()

                def observed_scope_revoke(
                    candidate: PluginRuntimeOperationScope,
                ) -> None:
                    if candidate is scope and not first_scope_revoke.is_set():
                        first_scope_revoke.set()
                        stop_reached_scope.wait()
                    original_scope_revoke(candidate)

                def stop_runtime() -> None:
                    asyncio.run(self.fixture.mounted_runtime.stop())
                    handler_counts_at_stop_return.append(self._memory_handler_call_count())

                with patch.object(
                    PluginRuntimeOperationScope,
                    "revoke",
                    new=observed_scope_revoke,
                ):
                    stopper = Thread(target=stop_runtime)
                    stopper.start()
                    stop_reached_scope.wait()
                    release_recertification.wait()
                    worker.join()
                    stopper.join()

        self.assertFalse(scope_lock_was_free)
        self.assertEqual(len(worker_errors), 1)
        self.assertIs(type(worker_errors[0]), AssertionError)
        self.assertEqual(handler_counts_at_stop_return, [1])
        attempt._revoke()

    def test_handler_certificate_rejects_callable_drift_before_invocation(self) -> None:
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        with self._patched_current_target():
            attempt = self._reacquire(acquisition)

        def drifted_handler(_request: object, _context: object) -> None:
            return None

        runtime = self.fixture.mounted_runtime.loading_result
        drifted_handlers = tuple(
            ProviderHandlerReference(
                provider_id=handler.provider_id,
                provider_plugin_id=handler.provider_plugin_id,
                capability_name=handler.capability_name,
                handler=(
                    drifted_handler
                    if handler.provider_id == MEMORY_PROVIDER_ID
                    else handler.handler
                ),
            )
            for handler in runtime.provider_handlers
        )
        self.fixture.mounted_runtime._loading_result = replace(
            runtime,
            provider_handlers=drifted_handlers,
        )

        operation = _open_memory_provider_database(
            attempt.prepared_database, corpus_binding=MemoryRebuildOperationBinding(attempt)
        )
        with (
            operation,
            self.assertRaisesRegex(
                _MemoryRevectorizationReacquisitionUnavailable,
                "^Memory revectorization reacquisition unavailable\\.$",
            ),
        ):
            attempt.handler_certificate._invoke_certified(
                database_operation=operation,
                request=MemoryRevectorizeRequest.from_payload({"schema_version": 1}),
                provider_context=operation.provider_context,
                on_handler_return=lambda: None,
            )
        attempt._revoke()

    def _acquire(
        self,
        lane: _MemoryRevectorizationJobAcquisitionLane,
    ) -> _MemoryRevectorizationJobAcquisition:
        self._prepare_lane(lane)
        result = _acquire_memory_revectorization_job(
            storage_provider=SQLiteConversationStorageProvider(
                database_path(self.fixture.app_home)
            ),
            app_home=self.fixture.app_home,
            job_id=self.job_id,
            lane=lane,
        )
        self.assertIs(
            result.state,
            _MemoryRevectorizationJobAcquisitionResultState.ACQUIRED,
        )
        assert result.acquisition is not None
        return result.acquisition

    def _prepare_lane(self, lane: _MemoryRevectorizationJobAcquisitionLane) -> None:
        if lane is _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH:
            return
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            record = store.get(self.job_id)
            assert record is not None
            if lane is (_MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION):
                if record.state is MemoryRevectorizeJobAuthorizationState.ACTIVE:
                    store.transition(
                        job_id=self.job_id,
                        authorization_digest=record.authorization_digest,
                        expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                        expected_acquisition_generation=record.acquisition_generation,
                        state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                        now=_TRANSITION_TIME,
                    )
                return
            if lane is (_MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION):
                if record.state is MemoryRevectorizeJobAuthorizationState.ACTIVE:
                    store.reserve_cutover(
                        job_id=self.job_id,
                        authorization_digest=record.authorization_digest,
                        expected_acquisition_generation=record.acquisition_generation,
                        now=_TRANSITION_TIME,
                    )
                return
        self.fail("unsupported acquisition lane")

    def _reacquire(
        self,
        acquisition: _MemoryRevectorizationJobAcquisition,
    ):
        return _reacquire_memory_revectorization_provider_attempt(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            acquisition=acquisition,
        )

    def _assert_unavailable(self, acquisition: _MemoryRevectorizationJobAcquisition) -> None:
        with self.assertRaisesRegex(
            _MemoryRevectorizationReacquisitionUnavailable,
            "^Memory revectorization reacquisition unavailable\\.$",
        ):
            self._reacquire(acquisition)

    def _memory_handler_call_count(self) -> int:
        if not self.fixture.memory_handler_log.exists():
            return 0
        return len(self.fixture.memory_handler_log.read_text(encoding="utf-8").splitlines())

    @contextmanager
    def _patched_current_target(
        self,
        *,
        eligibility: Any = None,
        target_binding: Any = None,
    ):
        with ExitStack() as stack:
            stack.enter_context(
                patch.object(
                    reacquisition,
                    "_inspect_memory_revectorization_target_eligibility",
                    return_value=(self.fixture.eligibility if eligibility is None else eligibility),
                )
            )
            stack.enter_context(
                patch.object(
                    reacquisition,
                    "resolve_model_embedding_operation_binding",
                    return_value=(
                        self.fixture.target_binding if target_binding is None else target_binding
                    ),
                )
            )
            yield

    def _set_active_generation(self, *, target=False, foreign=False):
        if target == foreign:
            raise AssertionError("one replacement role must be selected")
        space = (
            self.fixture.target_binding.vector_space
            if target
            else ModelEmbeddingVectorSpace.from_payload(
                {
                    **self.generation.vector_space.payload,
                    "provider_id": _FOREIGN_PROVIDER_ID,
                    "model_id": _FOREIGN_MODEL_ID,
                }
            )
        )
        generation = replace(
            self.generation, generation_pin="replacement-generation", vector_space=space
        )
        # Arrange a different promoted generation through the selected store's
        # atomic lifecycle, then exercise the host's acquisition classification.
        with self.provider.session() as session, session.transaction() as scope:
            store = session.memory_corpus
            state = store.begin_rebuild(
                owner=self.owner,
                job_id=self.job_id,
                source_generation_pin=self.generation.generation_pin,
                target=generation,
                scope=scope,
            )
            page = store.read_rebuild_page(owner=self.owner, expected=state, scope=scope)
            vector = struct.pack(f"<{space.dimensions}f", 1.0, *([0.0] * (space.dimensions - 1)))
            state = store.commit_rebuild_page(
                owner=self.owner,
                expected=state,
                page=page,
                vectors=tuple(vector for _ in page),
                scope=scope,
            )
            store.ready_rebuild(owner=self.owner, expected=state, scope=scope)
            store.promote_rebuild(owner=self.owner, job_id=self.job_id, scope=scope)

    def _delete_active_generation(self):
        # Deliberate fixture corruption: the selected pointer is absent even
        # though the old generation/receipt still exists. No private DB is used.
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            connection.execute(
                "DELETE FROM memory_corpus_active WHERE scope_key IN "
                "(SELECT scope_key FROM memory_corpus_scopes WHERE plugin_id=? AND memory_scope_id=?)",
                (MEMORY_PLUGIN_ID, MEMORY_SCOPE_ID),
            )


if __name__ == "__main__":
    unittest.main()
