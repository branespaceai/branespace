from __future__ import annotations

import asyncio
import struct
import unittest
from contextlib import closing
from dataclasses import replace
from threading import Barrier, Event, Thread
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.revectorizations.execution.reacquisition as reacquisition
from branespace.app.services.extensions.runtime import (
    PluginRuntimeOperationScope,
)
from branespace.app.services.memory.provider_databases.commands import (
    _open_memory_provider_database,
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
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.kernel.domain.memory.memory_operations import MemoryRevectorizeRequest
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from tests.integration.memory.provider_database.test_selected_corpus import MemoryCorpusContract
from tests.support.memory.revectorization.start import (
    GENERATION_PIN,
    MEMORY_PLUGIN_ID,
    MEMORY_SCOPE_ID,
    SOURCE_MODEL_ID,
    SOURCE_PROVIDER_ID,
    _cli_start,
    _patched_target,
    _pin_read_count,
    _revoke_target_grant,
    _temporary_fixture,
)

_TRANSITION_TIME = "2026-07-18T12:00:00Z"
_FOREIGN_PROVIDER_ID = "fixture.foreign.embedding.provider"
_FOREIGN_MODEL_ID = "fixture.foreign.embedding.model.v1"


class MemoryRevectorizationReacquisitionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = self.enterContext(_temporary_fixture())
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

    def test_child_grant_revocation_blocks_reacquisition(self) -> None:
        _revoke_target_grant(self.fixture)
        acquisition = self._acquire(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        with self._patched_current_target():
            self._assert_unavailable(acquisition)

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

    def _patched_current_target(self, *, eligibility=None, target_binding=None):
        return _patched_target(
            self.fixture,
            module=reacquisition,
            eligibility=eligibility,
            target_binding=target_binding,
        )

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
