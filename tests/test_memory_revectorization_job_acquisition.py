from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from branespace.app.services.memory_revectorizations.acquisition import (
    _ACQUISITION_OUTCOME_UNKNOWN_REASON,
    _ACQUISITION_UNAVAILABLE_REASON,
    _acquire_memory_revectorization_job,
    _MemoryRevectorizationJobAcquisitionLane,
    _MemoryRevectorizationJobAcquisitionResultState,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.memory_revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.memory_revectorizations import (
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizationValidationError,
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_BINDING_SCHEMA_ID,
    MODEL_EMBED_BINDING_SCHEMA_VERSION,
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from branespace.kernel.domain.runtime import (
    JOB_STATE_CHANGED_EVENT_TYPE,
    Job,
    JobState,
)
from branespace.kernel.ports.transactions import (
    TransactionCommitOutcomeUnknownError,
)
from branespace.kernel.services.runtime.service import RuntimeService

FIXED_TIME = datetime(2026, 7, 18, 9, 30, tzinfo=UTC)
NOW = "2026-07-18T09:00:00Z"
LATER = "2026-07-18T09:30:00Z"


def _digest(character: str) -> str:
    return "sha256:" + (character * 64)


@dataclass(frozen=True)
class _Parts:
    binding: MemoryRevectorizeBinding
    scope: MemoryRevectorizeAuthorityScope
    metadata: MemoryRevectorizeJobMetadata


def _parts(*, source_vector_space_digest: str = _digest("4")) -> _Parts:
    memory_plugin_id = "ai.branespace.memory.fixture"
    target_provider_id = "fixture.ollama.embedding"
    target_provider_plugin_id = "ai.branespace.provider.ollama"
    target_model_id = "qwen3-embedding:0.6b"
    target_connection_type_id = "ollama.local.runtime"
    target_vector_space_digest = _digest("7")
    target_scope = ModelEmbeddingAuthorityScope.from_parts(
        provider_id=target_provider_id,
        provider_plugin_id=target_provider_plugin_id,
        provider_class=PROVIDER_CLASS_LOCAL_RUNTIME,
        model_id=target_model_id,
        vector_space_digest=target_vector_space_digest,
        data_egress_class=DATA_EGRESS_CLASS_LOCAL_PROCESS,
        connection_type_id=target_connection_type_id,
    )
    target_binding = {
        "schema_id": MODEL_EMBED_BINDING_SCHEMA_ID,
        "schema_version": MODEL_EMBED_BINDING_SCHEMA_VERSION,
        "caller": {
            "plugin_id": memory_plugin_id,
            "activated_manifest_digest": _digest("1"),
        },
        "provider": {
            "provider_id": target_provider_id,
            "provider_plugin_id": target_provider_plugin_id,
            "capability_name": MODEL_EMBED_CAPABILITY_NAME,
            "risk_class": MODEL_EMBED_REQUIRED_RISK_CLASS.value,
            "activated_manifest_digest": _digest("5"),
            "runtime_artifact_revision": _digest("6"),
            "provider_class": PROVIDER_CLASS_LOCAL_RUNTIME,
            "data_egress_class": DATA_EGRESS_CLASS_LOCAL_PROCESS,
            "connection_type_id": target_connection_type_id,
        },
        "contract": {
            "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MODEL_EMBED_CONTRACT_ID,
            "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
        },
        "model": {"model_id": target_model_id},
        "vector_space": {
            "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
            "digest": target_vector_space_digest,
        },
    }
    binding = MemoryRevectorizeBinding.from_parts(
        provider_id="fixture.memory.revectorize",
        provider_plugin_id=memory_plugin_id,
        provider_activated_manifest_digest=_digest("1"),
        provider_runtime_artifact_revision=_digest("2"),
        memory_scope_id="agent.memory.scope.personal.v1",
        memory_scope_digest=_digest("3"),
        source_embedding_provider_id="fixture.previous.embedding",
        source_embedding_model_id="nomic-embed-text-v2-moe:latest",
        source_vector_space_digest=source_vector_space_digest,
        target_embedding_binding_payload=target_binding,
        target_embedding_authority_scope=target_scope,
        target_connection_type_digest=_digest("9"),
        desired_settings_revision="settings-revision-7",
    )
    scope = MemoryRevectorizeAuthorityScope.from_binding(binding)
    metadata = MemoryRevectorizeJobMetadata.from_binding(
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        idempotency_request_digest=_digest("8"),
        binding=binding,
        authority_scope=scope,
    )
    return _Parts(binding=binding, scope=scope, metadata=metadata)


class MemoryRevectorizationJobAcquisitionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.home = Path(self._tmpdir.name) / ".branespace"
        ensure_home(self.home)
        initialize_database(self.home)

    def test_queued_job_acquisition_transitions_running_and_returns_exact_evidence(
        self,
    ) -> None:
        parts, job, authorization = self._create_job_authorization()

        result = self._acquire(job.id)

        self.assertIs(
            result.state,
            _MemoryRevectorizationJobAcquisitionResultState.ACQUIRED,
        )
        acquisition = result.acquisition
        assert acquisition is not None
        self.assertEqual(acquisition.job.id, job.id)
        self.assertIs(acquisition.job.state, JobState.RUNNING)
        self.assertEqual(acquisition.authorization_record.authorization, authorization)
        self.assertEqual(acquisition.metadata.payload, parts.metadata.payload)
        self.assertEqual(acquisition.binding.schema_id, parts.binding.schema_id)
        self.assertEqual(acquisition.binding.digest, parts.binding.digest)
        self.assertEqual(acquisition.authority_scope.schema_id, parts.scope.schema_id)
        self.assertEqual(acquisition.authority_scope.digest, parts.scope.digest)
        self.assertEqual(acquisition.acquisition_generation, 1)
        self.assertTrue(acquisition.permits_model_batches)
        self.assertNotIn(job.id, repr(acquisition))
        self.assertNotIn(authorization.digest, repr(result))

        with closing(connect_existing_database(database_path(self.home))) as connection:
            reread_job = SQLiteRuntimeStore(connection).get_job(job.id)
            reread_authorization = SQLiteMemoryRevectorizeJobAuthorizationStore(connection).get(
                job.id
            )
            transitions = tuple(
                event
                for event in SQLiteEventStore(connection).list_events()
                if event.event_type == JOB_STATE_CHANGED_EVENT_TYPE
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM moves").fetchone()[0],
                0,
            )

        assert reread_job is not None
        assert reread_authorization is not None
        self.assertIs(reread_job.state, JobState.RUNNING)
        self.assertEqual(reread_authorization.acquisition_generation, 1)
        self.assertEqual(len(transitions), 1)
        self.assertEqual(
            transitions[0].payload,
            {
                "job_id": job.id,
                "from_state": "queued",
                "to_state": "running",
            },
        )

    def test_reacquisition_advances_stale_context_fence_without_duplicate_event(
        self,
    ) -> None:
        _, job, authorization = self._create_job_authorization()
        first = self._acquire(job.id)
        second = self._acquire(job.id)
        assert first.acquisition is not None
        assert second.acquisition is not None

        self.assertEqual(first.acquisition.acquisition_generation, 1)
        self.assertEqual(second.acquisition.acquisition_generation, 2)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            with self.assertRaisesRegex(
                MemoryRevectorizationValidationError,
                "lost its fence",
            ):
                store.transition(
                    job_id=job.id,
                    authorization_digest=authorization.digest,
                    expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                    expected_acquisition_generation=1,
                    state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                    now=LATER,
                )
            transitions = tuple(
                event
                for event in SQLiteEventStore(connection).list_events()
                if event.event_type == JOB_STATE_CHANGED_EVENT_TYPE
            )
        self.assertEqual(len(transitions), 1)

    def test_concurrent_reacquisitions_serialize_into_unique_generations(self) -> None:
        _, job, _ = self._create_job_authorization()
        barrier = Barrier(2)

        def clock() -> datetime:
            barrier.wait(timeout=5)
            return FIXED_TIME

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = tuple(
                executor.map(
                    lambda _: _acquire_memory_revectorization_job(
                        app_home=self.home,
                        job_id=job.id,
                        lane=_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
                        clock=clock,
                    ),
                    range(2),
                )
            )

        self.assertEqual(
            {result.state for result in results},
            {_MemoryRevectorizationJobAcquisitionResultState.ACQUIRED},
        )
        self.assertEqual(
            {
                result.acquisition.acquisition_generation
                for result in results
                if result.acquisition is not None
            },
            {1, 2},
        )
        with closing(connect_existing_database(database_path(self.home))) as connection:
            transitions = tuple(
                event
                for event in SQLiteEventStore(connection).list_events()
                if event.event_type == JOB_STATE_CHANGED_EVENT_TYPE
            )
        self.assertEqual(len(transitions), 1)

    def test_active_and_cancel_reconciliation_lanes_are_not_interchangeable(self) -> None:
        _, job, authorization = self._create_job_authorization()

        wrong_lane = self._acquire(
            job.id,
            lane=(_MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION),
        )
        self.assertIs(
            wrong_lane.state,
            _MemoryRevectorizationJobAcquisitionResultState.UNAVAILABLE,
        )
        active = self._acquire(job.id)
        assert active.acquisition is not None
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).transition(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=active.acquisition.acquisition_generation,
                state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                now=LATER,
            )

        active_after_cancel = self._acquire(job.id)
        cancellation = self._acquire(
            job.id,
            lane=(_MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION),
        )

        self.assertIs(
            active_after_cancel.state,
            _MemoryRevectorizationJobAcquisitionResultState.UNAVAILABLE,
        )
        self.assertIs(
            cancellation.state,
            _MemoryRevectorizationJobAcquisitionResultState.ACQUIRED,
        )
        assert cancellation.acquisition is not None
        self.assertFalse(cancellation.acquisition.permits_model_batches)
        self.assertIs(
            cancellation.acquisition.authorization_record.state,
            MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
        )

    def test_cutover_reconciliation_lane_is_distinct_and_never_batch_authority(self) -> None:
        _, job, authorization = self._create_job_authorization()
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLitePluginSettingsStore(connection).upsert(
                plugin_id="ai.branespace.memory.fixture",
                plugin_version="1.0.0",
                manifest_digest=_digest("1"),
                revision="settings-revision-7",
                settings={},
            )
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).reserve_cutover(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_acquisition_generation=0,
                now=NOW,
            )

        active = self._acquire(job.id)
        cutover = self._acquire(
            job.id,
            lane=(_MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION),
        )

        self.assertIs(
            active.state,
            _MemoryRevectorizationJobAcquisitionResultState.UNAVAILABLE,
        )
        self.assertIs(
            cutover.state,
            _MemoryRevectorizationJobAcquisitionResultState.ACQUIRED,
        )
        assert cutover.acquisition is not None
        self.assertFalse(cutover.acquisition.permits_model_batches)
        self.assertIs(
            cutover.acquisition.authorization_record.state,
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
        )

    def test_missing_wrong_type_terminal_mismatch_and_open_lane_fail_closed(self) -> None:
        missing = self._acquire("123e4567-e89b-42d3-a456-426614174000")
        malformed = self._acquire(" not-a-job-id ")
        _, job, authorization = self._create_job_authorization()

        with closing(connect_existing_database(database_path(self.home))) as connection:
            wrong_type = SQLiteRuntimeStore(connection).create_job(
                job_type="fixture.other.job",
                payload={},
            )
        wrong_type_result = self._acquire(wrong_type.id)
        open_lane_result = _acquire_memory_revectorization_job(
            app_home=self.home,
            job_id=job.id,
            lane=MemoryRevectorizeJobAuthorizationState.INVALIDATED,  # type: ignore[arg-type]
            clock=lambda: FIXED_TIME,
        )

        acquired = self._acquire(job.id)
        assert acquired.acquisition is not None
        with closing(connect_existing_database(database_path(self.home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime_service = RuntimeService(
                runtime=SQLiteRuntimeStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                SQLiteMemoryRevectorizeJobAuthorizationStore(connection).transition(
                    job_id=job.id,
                    authorization_digest=authorization.digest,
                    expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                    expected_acquisition_generation=(acquired.acquisition.acquisition_generation),
                    state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                    now=LATER,
                )
                runtime_service.transition_job_in_current_transaction(
                    scope=scope,
                    job_id=job.id,
                    state=JobState.FAILED,
                    actor_id=None,
                )
        terminal = self._acquire(job.id)

        for result in (
            missing,
            malformed,
            wrong_type_result,
            open_lane_result,
            terminal,
        ):
            with self.subTest(result=result.state):
                self.assertIs(
                    result.state,
                    _MemoryRevectorizationJobAcquisitionResultState.UNAVAILABLE,
                )
                self.assertEqual(result.reason, _ACQUISITION_UNAVAILABLE_REASON)
                self.assertIsNone(result.acquisition)

    def test_valid_but_mismatched_job_metadata_rolls_back_without_acquiring(self) -> None:
        _, job, _ = self._create_job_authorization()
        mismatched = _parts(source_vector_space_digest=_digest("a"))
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(
                "DROP TRIGGER jobs_memory_revectorization_authorization_identity_guard"
            )
            connection.execute(
                "UPDATE jobs SET payload_json = ? WHERE id = ?",
                (encode_canonical_json(dict(mismatched.metadata.payload)), job.id),
            )

        result = self._acquire(job.id)

        self.assertIs(
            result.state,
            _MemoryRevectorizationJobAcquisitionResultState.UNAVAILABLE,
        )
        with closing(connect_existing_database(database_path(self.home))) as connection:
            reread_job = SQLiteRuntimeStore(connection).get_job(job.id)
            reread_authorization = SQLiteMemoryRevectorizeJobAuthorizationStore(connection).get(
                job.id
            )
            transitions = tuple(
                event
                for event in SQLiteEventStore(connection).list_events()
                if event.event_type == JOB_STATE_CHANGED_EVENT_TYPE
            )
        assert reread_job is not None
        assert reread_authorization is not None
        self.assertIs(reread_job.state, JobState.QUEUED)
        self.assertEqual(reread_authorization.acquisition_generation, 0)
        self.assertEqual(transitions, ())

    def test_commit_outcome_unknown_is_distinct_and_carries_no_authority(self) -> None:
        _, job, _ = self._create_job_authorization()
        original_transaction = SQLiteUnitOfWork.transaction

        @contextmanager
        def transaction_with_unknown_commit(self: SQLiteUnitOfWork):
            with original_transaction(self) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("injected uncertainty")

        with patch.object(
            SQLiteUnitOfWork,
            "transaction",
            transaction_with_unknown_commit,
        ):
            result = self._acquire(job.id)

        self.assertIs(
            result.state,
            _MemoryRevectorizationJobAcquisitionResultState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(result.reason, _ACQUISITION_OUTCOME_UNKNOWN_REASON)
        self.assertIsNone(result.acquisition)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            reread_job = SQLiteRuntimeStore(connection).get_job(job.id)
            reread_authorization = SQLiteMemoryRevectorizeJobAuthorizationStore(connection).get(
                job.id
            )
        assert reread_job is not None
        assert reread_authorization is not None
        self.assertIs(reread_job.state, JobState.RUNNING)
        self.assertEqual(reread_authorization.acquisition_generation, 1)

    def _create_job_authorization(
        self,
    ) -> tuple[_Parts, Job, MemoryRevectorizeJobAuthorization]:
        parts = _parts()
        with closing(connect_existing_database(database_path(self.home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime_service = RuntimeService(
                runtime=SQLiteRuntimeStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                job = runtime_service.create_job_in_current_transaction(
                    scope=scope,
                    job_type=MEMORY_REVECTORIZE_JOB_TYPE,
                    payload=parts.metadata.payload,
                    actor_id=None,
                )
                authorization = MemoryRevectorizeJobAuthorization.from_parts(
                    job_id=job.id,
                    job_metadata=parts.metadata,
                    binding=parts.binding,
                    authority_scope=parts.scope,
                )
                SQLiteMemoryRevectorizeJobAuthorizationStore(connection).create(
                    authorization=authorization,
                    now=NOW,
                )
        return parts, job, authorization

    def _acquire(
        self,
        job_id: str,
        *,
        lane: _MemoryRevectorizationJobAcquisitionLane = (
            _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH
        ),
    ):
        return _acquire_memory_revectorization_job(
            app_home=self.home,
            job_id=job_id,
            lane=lane,
            clock=lambda: FIXED_TIME,
        )


if __name__ == "__main__":
    unittest.main()
