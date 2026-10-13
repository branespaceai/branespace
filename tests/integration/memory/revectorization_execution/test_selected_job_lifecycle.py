"""Job acquisition and terminal publication through real selected storage."""

import os
import unittest
from datetime import UTC, datetime

from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _acquire_memory_revectorization_job,
)
from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _MemoryRevectorizationJobAcquisitionLane as Lane,
)
from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _MemoryRevectorizationJobAcquisitionResultState as AcquisitionState,
)
from branespace.app.services.memory.revectorizations.execution.terminal_reconciliation import (
    _MemoryRevectorizationTerminalKind as Kind,
)
from branespace.app.services.memory.revectorizations.execution.terminal_reconciliation import (
    _MemoryRevectorizationTerminalReconciliationState as TerminalState,
)
from branespace.app.services.memory.revectorizations.execution.terminal_reconciliation import (
    _reconcile_memory_revectorization_terminal,
)
from branespace.app.services.memory.revectorizations.operator.cancel import (
    _cancel_memory_revectorization_from_local_http,
)
from branespace.app.services.memory.revectorizations.operator.queries import (
    get_memory_revectorization_status,
)
from branespace.kernel.domain.extensions.runtime import JOB_STATE_CHANGED_EVENT_TYPE, JobState
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState as State,
)
from tests.integration.memory.revectorization_storage.test_selected_authorizations import (
    SelectedAuthorizationContract,
)
from tests.integration.substrate.persistence import test_conversation_storage as storage


def clock():
    return datetime(2026, 7, 18, 10, tzinfo=UTC)


class SelectedJobLifecycle:
    create = SelectedAuthorizationContract.create
    settings = SelectedAuthorizationContract.settings
    reserve = SelectedAuthorizationContract.reserve
    transition = SelectedAuthorizationContract.transition

    def acquire(self, record, lane=Lane.ACTIVE_BATCH):
        result = _acquire_memory_revectorization_job(
            storage_provider=self.reopen(),
            app_home=self.home,
            job_id=record.job_id,
            lane=lane,
            clock=clock,
        )
        self.assertEqual(result.state, AcquisitionState.ACQUIRED)
        return result.acquisition

    def reconcile(self, acquisition, kind):
        return _reconcile_memory_revectorization_terminal(
            storage_provider=self.reopen(),
            app_home=self.home,
            acquisition=acquisition,
            terminal_kind=kind,
            clock=clock,
        )

    def assert_history(self, record, final_state):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            job = session.runtime.get_job(record.job_id)
            authorization = session.memory_authorizations.get(record.job_id)
            events = tuple(
                e
                for e in session.events.list_events_by_type(
                    event_types=(JOB_STATE_CHANGED_EVENT_TYPE,)
                )
                if e.payload.get("job_id") == record.job_id
            )
        self.assertEqual(job.state, final_state)
        self.assertEqual(authorization.state, State.INVALIDATED)
        self.assertEqual([e.payload["to_state"] for e in events], ["running", final_state.value])

    def test_cancel_restart_reacquisition_then_terminal_reconciliation(self):
        record = self.create()
        first = self.acquire(record)
        arguments = dict(
            storage_provider=self.reopen(),
            home=self.home,
            job_id=record.job_id,
            verified_authority_scope="fixture-selected-owner",
            idempotency_key="cancel-one",
        )
        cancellation = _cancel_memory_revectorization_from_local_http(**arguments)
        self.assertEqual(cancellation.result_state, "cancel_requested")
        replay = _cancel_memory_revectorization_from_local_http(**arguments)
        self.assertEqual(replay.result_state, "duplicate_completed")
        status = get_memory_revectorization_status(
            storage_provider=self.reopen(), app_home=self.home, job_id=record.job_id
        )
        self.assertEqual(status.result_state, "found")
        self.assertEqual(status.authorization_state, "cancel_requested")
        restarted = self.acquire(record, Lane.CANCEL_REQUESTED_RECONCILIATION)
        stale = self.reconcile(first, Kind.ABANDONMENT)
        self.assertEqual(stale.state, TerminalState.UNAVAILABLE)
        result = self.reconcile(restarted, Kind.ABANDONMENT)
        self.assertEqual(result.state, TerminalState.COMMITTED)
        self.assert_history(record, JobState.CANCELLED)
        repeated = self.reconcile(restarted, Kind.ABANDONMENT)
        self.assertEqual(repeated.state, TerminalState.UNAVAILABLE)
        self.assert_history(record, JobState.CANCELLED)

    def test_promotion_reconciliation_invalidates_authority_before_completion(self):
        record = self.create()
        self.settings(record.provider_plugin_id, "settings-revision-7")
        first = self.acquire(record)
        self.reserve(first.authorization_record)
        restarted = self.acquire(record, Lane.CUTOVER_RESERVED_RECONCILIATION)
        result = self.reconcile(restarted, Kind.PROMOTION)
        self.assertEqual(result.state, TerminalState.COMMITTED)
        self.assert_history(record, JobState.COMPLETED)


class SQLiteSelectedJobLifecycleTests(SelectedJobLifecycle, unittest.TestCase):
    setUp = storage.SQLiteConversationStorageTests.setUp
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedJobLifecycleTests(SelectedJobLifecycle, unittest.TestCase):
    setUp = storage.PostgreSQLConversationStorageTests.setUp
    reopen = storage.PostgreSQLConversationStorageTests.reopen
