from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _ACQUISITION_OUTCOME_UNKNOWN_REASON,
    _acquire_memory_revectorization_job,
    _MemoryRevectorizationJobAcquisitionLane,
    _MemoryRevectorizationJobAcquisitionResultState,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import (
    JOB_STATE_CHANGED_EVENT_TYPE,
    JobState,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MemoryRevectorizationValidationError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
)
from tests.support.memory.revectorization.acquisition import (
    NOW,
    _create_job_authorization,
    _install_sealed_settings,
)
from tests.support.substrate.home import initialized_home

FIXED_TIME = datetime(2026, 7, 18, 9, 30, tzinfo=UTC)
LATER = "2026-07-18T09:30:00Z"


def _job_transitions(connection):
    return tuple(
        event
        for event in SQLiteEventStore(connection).list_events()
        if event.event_type == JOB_STATE_CHANGED_EVENT_TYPE
    )


class MemoryRevectorizationJobAcquisitionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.home = initialized_home(Path(self._tmpdir.name))

    def test_reacquisition_advances_stale_context_fence_without_duplicate_event(
        self,
    ) -> None:
        _, job, authorization = _create_job_authorization(self.home)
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
            transitions = _job_transitions(connection)
        self.assertEqual(len(transitions), 1)

    def test_concurrent_reacquisitions_serialize_into_unique_generations(self) -> None:
        _, job, _ = _create_job_authorization(self.home)
        barrier = Barrier(2)

        def clock() -> datetime:
            barrier.wait(timeout=5)
            return FIXED_TIME

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = tuple(
                executor.map(
                    lambda _: _acquire_memory_revectorization_job(
                        storage_provider=SQLiteConversationStorageProvider(
                            database_path(self.home)
                        ),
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
            transitions = _job_transitions(connection)
        self.assertEqual(len(transitions), 1)

    def test_active_and_cancel_reconciliation_lanes_are_not_interchangeable(self) -> None:
        _, job, authorization = _create_job_authorization(self.home)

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
        _, job, authorization = _create_job_authorization(self.home)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            _install_sealed_settings(connection)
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

    def test_commit_outcome_unknown_is_distinct_and_carries_no_authority(self) -> None:
        _, job, _ = _create_job_authorization(self.home)
        original_transaction = SQLiteUnitOfWork.transaction

        @contextmanager
        def transaction_with_unknown_commit(
            self: SQLiteUnitOfWork, *, defer_unstarted: bool = False
        ):
            with original_transaction(self, defer_unstarted=defer_unstarted) as scope:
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

    def _acquire(
        self,
        job_id: str,
        *,
        lane: _MemoryRevectorizationJobAcquisitionLane = (
            _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH
        ),
    ):
        return _acquire_memory_revectorization_job(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.home)),
            app_home=self.home,
            job_id=job_id,
            lane=lane,
            clock=lambda: FIXED_TIME,
        )


if __name__ == "__main__":
    unittest.main()
