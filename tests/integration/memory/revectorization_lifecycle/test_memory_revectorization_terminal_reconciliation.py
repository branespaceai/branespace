from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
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
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import (
    JOB_STATE_CHANGED_EVENT_TYPE,
    Job,
    JobState,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.support.memory.revectorization.acquisition import (
    NOW,
    _create_job_authorization,
)
from tests.support.substrate.home import initialized_home

FIXED_TIME = datetime(2026, 7, 18, 9, 30, tzinfo=UTC)

LATER = "2026-07-18T09:30:00Z"


@dataclass(frozen=True)
class _DurableSnapshot:
    job: Job | None
    authorization: MemoryRevectorizeJobAuthorizationRecord | None
    events: tuple[Event, ...]
    run_count: int
    move_count: int


class MemoryRevectorizationTerminalReconciliationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        selected = self.enterContext(closing(select_core_storage(self.home)))
        self.storage_provider = selected.conversation_storage()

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

        result = self._reconcile(stale)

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
            result = self._reconcile(acquisition)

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
            result = self._reconcile(acquisition)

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

    def _prepare_abandonment_acquisition(
        self,
    ) -> tuple[Job, _MemoryRevectorizationJobAcquisition]:
        _, job, authorization = _create_job_authorization(self.home)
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
        terminal_kind: _MemoryRevectorizationTerminalKind = (
            _MemoryRevectorizationTerminalKind.ABANDONMENT
        ),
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
