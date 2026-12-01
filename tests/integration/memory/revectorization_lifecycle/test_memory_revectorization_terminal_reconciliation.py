from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _acquire_memory_revectorization_job,
    _MemoryRevectorizationJobAcquisition,
    _MemoryRevectorizationJobAcquisitionLane,
    _MemoryRevectorizationJobAcquisitionResultState,
)
from branespace.app.services.memory.revectorizations.execution.terminal_reconciliation import (
    _MemoryRevectorizationTerminalKind,
    _MemoryRevectorizationTerminalReconciliationState,
    _reconcile_memory_revectorization_terminal,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import (
    JOB_STATE_CHANGED_EVENT_TYPE,
    Job,
    JobState,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.memory.revectorization_bindings import (
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_BINDING_SCHEMA_ID,
    MODEL_EMBED_BINDING_SCHEMA_VERSION,
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.substrate.home import initialized_home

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


@dataclass(frozen=True)
class _DurableSnapshot:
    job: Job | None
    authorization: MemoryRevectorizeJobAuthorizationRecord | None
    events: tuple[Event, ...]
    run_count: int
    move_count: int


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


class MemoryRevectorizationTerminalReconciliationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.home = initialized_home(Path(self._tmpdir.name))
        selected = self.enterContext(closing(select_core_storage(self.home)))
        self.storage_provider = selected.conversation_storage()

    def test_promotion_invalidates_before_completing_and_emits_one_terminal_event(
        self,
    ) -> None:
        _, job, authorization = self._create_job_authorization()
        self._install_sealed_settings()
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).reserve_cutover(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_acquisition_generation=0,
                now=NOW,
            )
        acquisition = self._acquire(
            job.id,
            lane=(_MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION),
        )

        order: list[str] = []
        original_authorization_transition = SQLiteMemoryRevectorizeJobAuthorizationStore.transition
        original_job_transition = RuntimeService.transition_job_in_current_transaction

        def tracked_authorization_transition(
            store: SQLiteMemoryRevectorizeJobAuthorizationStore,
            **kwargs: object,
        ) -> MemoryRevectorizeJobAuthorizationRecord:
            order.append("authorization_invalidated")
            return original_authorization_transition(store, **kwargs)  # type: ignore[arg-type]

        def tracked_job_transition(
            service: RuntimeService,
            **kwargs: object,
        ) -> Job:
            order.append("job_terminalized")
            return original_job_transition(service, **kwargs)  # type: ignore[arg-type]

        with (
            patch.object(
                SQLiteMemoryRevectorizeJobAuthorizationStore,
                "transition",
                tracked_authorization_transition,
            ),
            patch.object(
                RuntimeService,
                "transition_job_in_current_transaction",
                tracked_job_transition,
            ),
        ):
            result = self._reconcile(
                acquisition,
                terminal_kind=_MemoryRevectorizationTerminalKind.PROMOTION,
            )

        self.assertIs(
            result.state,
            _MemoryRevectorizationTerminalReconciliationState.COMMITTED,
        )
        self.assertEqual(order, ["authorization_invalidated", "job_terminalized"])
        snapshot = self._snapshot(job.id)
        assert snapshot.job is not None
        assert snapshot.authorization is not None
        self.assertIs(snapshot.job.state, JobState.COMPLETED)
        self.assertIs(
            snapshot.authorization.state,
            MemoryRevectorizeJobAuthorizationState.INVALIDATED,
        )
        self.assertEqual(snapshot.authorization.cutover_reserved_at, NOW)
        self.assertEqual(snapshot.authorization.invalidated_at, LATER)
        self.assertEqual(snapshot.run_count, 0)
        self.assertEqual(snapshot.move_count, 0)
        self.assertEqual(
            tuple(event.payload for event in snapshot.events),
            (
                {
                    "job_id": job.id,
                    "from_state": "queued",
                    "to_state": "running",
                },
                {
                    "job_id": job.id,
                    "from_state": "running",
                    "to_state": "completed",
                },
            ),
        )

    def test_abandonment_invalidates_cancel_authority_then_cancels_job(self) -> None:
        _, job, authorization = self._create_job_authorization()
        active = self._acquire(job.id)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).transition(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=active.acquisition_generation,
                state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                now=NOW,
            )
        cancellation = self._acquire(
            job.id,
            lane=(_MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION),
        )

        result = self._reconcile(
            cancellation,
            terminal_kind=_MemoryRevectorizationTerminalKind.ABANDONMENT,
        )

        self.assertIs(
            result.state,
            _MemoryRevectorizationTerminalReconciliationState.COMMITTED,
        )
        snapshot = self._snapshot(job.id)
        assert snapshot.job is not None
        assert snapshot.authorization is not None
        self.assertIs(snapshot.job.state, JobState.CANCELLED)
        self.assertIs(
            snapshot.authorization.state,
            MemoryRevectorizeJobAuthorizationState.INVALIDATED,
        )
        self.assertEqual(snapshot.authorization.cancel_requested_at, NOW)
        self.assertEqual(snapshot.authorization.invalidated_at, LATER)
        self.assertEqual(snapshot.events[-1].payload["to_state"], "cancelled")

    def test_ordinary_failure_is_not_a_terminal_kind_and_leaves_job_live(
        self,
    ) -> None:
        _, job, _ = self._create_job_authorization()
        acquisition = self._acquire(job.id)
        before = self._snapshot(job.id)

        wrong_lane = self._reconcile(
            acquisition,
            terminal_kind=_MemoryRevectorizationTerminalKind.PROMOTION,
        )
        open_kind = _reconcile_memory_revectorization_terminal(
            storage_provider=self.storage_provider,
            app_home=self.home,
            acquisition=acquisition,
            terminal_kind="ordinary_failure",  # type: ignore[arg-type]
            clock=lambda: FIXED_TIME,
        )
        wrong_acquisition = _reconcile_memory_revectorization_terminal(
            storage_provider=self.storage_provider,
            app_home=self.home,
            acquisition=object(),  # type: ignore[arg-type]
            terminal_kind=_MemoryRevectorizationTerminalKind.ABANDONMENT,
            clock=lambda: FIXED_TIME,
        )

        for result in (wrong_lane, open_kind, wrong_acquisition):
            self.assertIs(
                result.state,
                _MemoryRevectorizationTerminalReconciliationState.UNAVAILABLE,
            )
        after = self._snapshot(job.id)
        self.assertEqual(after, before)
        assert after.job is not None
        assert after.authorization is not None
        self.assertIs(after.job.state, JobState.RUNNING)
        self.assertIs(
            after.authorization.state,
            MemoryRevectorizeJobAuthorizationState.ACTIVE,
        )

    def test_stale_acquisition_generation_fails_closed_without_mutation(self) -> None:
        job, stale = self._prepare_abandonment_acquisition()
        current = self._acquire(
            job.id,
            lane=(_MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION),
        )
        self.assertGreater(
            current.acquisition_generation,
            stale.acquisition_generation,
        )
        before = self._snapshot(job.id)

        result = self._reconcile(
            stale,
            terminal_kind=_MemoryRevectorizationTerminalKind.ABANDONMENT,
        )

        self.assertIs(
            result.state,
            _MemoryRevectorizationTerminalReconciliationState.UNAVAILABLE,
        )
        self.assertEqual(self._snapshot(job.id), before)

    def test_typed_metadata_drift_fails_closed_without_mutation(self) -> None:
        job, acquisition = self._prepare_abandonment_acquisition()
        mismatched = _parts(source_vector_space_digest=_digest("a"))
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(
                "DROP TRIGGER jobs_memory_revectorization_authorization_identity_guard"
            )
            connection.execute(
                "UPDATE jobs SET payload_json = ? WHERE id = ?",
                (encode_canonical_json(dict(mismatched.metadata.payload)), job.id),
            )
        before = self._snapshot(job.id)
        assert before.job is not None
        self.assertEqual(before.job.payload, mismatched.metadata.payload)
        self.assertNotEqual(before.job.payload, acquisition.job.payload)

        result = self._reconcile(
            acquisition,
            terminal_kind=_MemoryRevectorizationTerminalKind.ABANDONMENT,
        )

        self.assertIs(
            result.state,
            _MemoryRevectorizationTerminalReconciliationState.UNAVAILABLE,
        )
        self.assertEqual(self._snapshot(job.id), before)

    def test_event_append_failure_rolls_back_authorization_and_job(self) -> None:
        job, acquisition = self._prepare_abandonment_acquisition()
        before = self._snapshot(job.id)

        with patch.object(
            SQLiteEventStore,
            "append",
            side_effect=RuntimeError("injected terminal event failure"),
        ):
            result = self._reconcile(
                acquisition,
                terminal_kind=_MemoryRevectorizationTerminalKind.ABANDONMENT,
            )

        self.assertIs(
            result.state,
            _MemoryRevectorizationTerminalReconciliationState.UNAVAILABLE,
        )
        self.assertEqual(self._snapshot(job.id), before)

    def test_commit_outcome_unknown_never_claims_committed_terminalization(self) -> None:
        job, acquisition = self._prepare_abandonment_acquisition()
        original_transaction = SQLiteUnitOfWork.transaction

        @contextmanager
        def transaction_with_unknown_commit(self: SQLiteUnitOfWork, *, defer_unstarted=False):
            with original_transaction(self, defer_unstarted=defer_unstarted) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("injected uncertainty")

        with patch.object(
            SQLiteUnitOfWork,
            "transaction",
            transaction_with_unknown_commit,
        ):
            result = self._reconcile(
                acquisition,
                terminal_kind=_MemoryRevectorizationTerminalKind.ABANDONMENT,
            )

        self.assertIs(
            result.state,
            _MemoryRevectorizationTerminalReconciliationState.OUTCOME_UNKNOWN,
        )
        snapshot = self._snapshot(job.id)
        assert snapshot.job is not None
        assert snapshot.authorization is not None
        self.assertIs(snapshot.job.state, JobState.CANCELLED)
        self.assertIs(
            snapshot.authorization.state,
            MemoryRevectorizeJobAuthorizationState.INVALIDATED,
        )

    def test_repeat_terminalization_fails_closed_without_duplicate_event(self) -> None:
        job, acquisition = self._prepare_abandonment_acquisition()
        first = self._reconcile(
            acquisition,
            terminal_kind=_MemoryRevectorizationTerminalKind.ABANDONMENT,
        )
        self.assertIs(
            first.state,
            _MemoryRevectorizationTerminalReconciliationState.COMMITTED,
        )
        before = self._snapshot(job.id)

        second = self._reconcile(
            acquisition,
            terminal_kind=_MemoryRevectorizationTerminalKind.ABANDONMENT,
        )

        self.assertIs(
            second.state,
            _MemoryRevectorizationTerminalReconciliationState.UNAVAILABLE,
        )
        self.assertEqual(self._snapshot(job.id), before)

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

    def _install_sealed_settings(self) -> None:
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLitePluginSettingsStore(connection).upsert(
                plugin_id="ai.branespace.memory.fixture",
                plugin_version="1.0.0",
                manifest_digest=_digest("1"),
                revision="settings-revision-7",
                settings={},
            )

    def _prepare_abandonment_acquisition(
        self,
    ) -> tuple[Job, _MemoryRevectorizationJobAcquisition]:
        _, job, authorization = self._create_job_authorization()
        active = self._acquire(job.id)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).transition(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=active.acquisition_generation,
                state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                now=NOW,
            )
        return job, self._acquire(
            job.id,
            lane=(_MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION),
        )

    def _acquire(
        self,
        job_id: str,
        *,
        lane: _MemoryRevectorizationJobAcquisitionLane = (
            _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH
        ),
    ) -> _MemoryRevectorizationJobAcquisition:
        result = _acquire_memory_revectorization_job(
            storage_provider=self.storage_provider,
            app_home=self.home,
            job_id=job_id,
            lane=lane,
            clock=lambda: FIXED_TIME,
        )
        self.assertIs(
            result.state,
            _MemoryRevectorizationJobAcquisitionResultState.ACQUIRED,
        )
        assert result.acquisition is not None
        return result.acquisition

    def _reconcile(
        self,
        acquisition: _MemoryRevectorizationJobAcquisition,
        *,
        terminal_kind: _MemoryRevectorizationTerminalKind,
    ):
        return _reconcile_memory_revectorization_terminal(
            storage_provider=self.storage_provider,
            app_home=self.home,
            acquisition=acquisition,
            terminal_kind=terminal_kind,
            clock=lambda: FIXED_TIME,
        )

    def _snapshot(self, job_id: str) -> _DurableSnapshot:
        with closing(connect_existing_database(database_path(self.home))) as connection:
            job = SQLiteRuntimeStore(connection).get_job(job_id)
            authorization = SQLiteMemoryRevectorizeJobAuthorizationStore(connection).get(job_id)
            events = tuple(
                event
                for event in SQLiteEventStore(connection).list_events()
                if event.event_type == JOB_STATE_CHANGED_EVENT_TYPE
                and event.payload.get("job_id") == job_id
            )
            run_count = connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
            move_count = connection.execute("SELECT COUNT(*) FROM moves").fetchone()[0]
        return _DurableSnapshot(
            job=job,
            authorization=authorization,
            events=events,
            run_count=run_count,
            move_count=move_count,
        )


if __name__ == "__main__":
    unittest.main()
