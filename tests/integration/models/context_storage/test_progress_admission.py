import sqlite3
import unittest
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Barrier, Event
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.common.agent_custody.context_journal import progress as adapter_progress
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import CompactionProgress
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.models.context_journal import ContextProgressAdmissionBusy
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommittedCleanupError,
    TransactionError,
    TransactionScopeError,
)
from branespace.kernel.services.branes.local_identity import LocalIdentityBootstrap
from tests.integration.models.context import test_journal


class SQLiteContextProgressAdmissionTests(unittest.TestCase):
    prepare_provider = test_journal.ContextJournalTests.prepare_provider
    begin = test_journal.ContextJournalTests.begin

    def setUp(self):
        test_journal.ContextJournalTests.setUp(self)
        physical = SQLiteConnectionOwner(
            self.provider.path, expected_identity=self.provider.expected_identity
        )
        self.addCleanup(physical.close)
        self.provider = replace(self.provider, connection_owner=physical)
        self.pool = physical._owner
        self.journal = self.begin()
        self.progress = CompactionProgress(self.journal.operation_id, "compacting")
        self.before = self._events()

    def _events(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return self.journal.owned_status_events(session)

    @contextmanager
    def _occupied_roots(self, *, release_after_first, after_release=None):
        # Occupy both physical slots from independent borrowers. Release on the
        # observed first deadline so correctness does not depend on thread timing.
        ready, release = Barrier(3), Event()

        def hold_read():
            with self.provider.session(readonly=True):
                ready.wait(timeout=10)
                if not release.wait(timeout=10):
                    raise AssertionError("test did not release occupied roots")

        with ThreadPoolExecutor(max_workers=2) as workers:
            holders = [workers.submit(hold_read) for _ in range(2)]
            try:
                ready.wait(timeout=10)

                def timeout(*_):
                    if release_after_first:
                        release.set()
                        for holder in holders:
                            holder.result(timeout=5)
                        if after_release is not None:
                            after_release()

                report = Mock(side_effect=timeout)
                with (
                    patch.object(self.pool, "_wait_timeout", 0.025),
                    patch.object(self.pool, "_on_admission_timeout", report),
                ):
                    yield report
            finally:
                release.set()
                for holder in holders:
                    holder.result(timeout=5)

    def test_one_writer_expiry_persists_one_progress_event(self):
        with self._occupied_roots(release_after_first=True) as refused:
            received = self.journal.record_progress(self.progress)
        refused.assert_called_once()
        self.assertEqual(received, self.journal.read_status())
        self.assertEqual(replace(received, revision=None), self.progress)
        self.assertEqual(len(self._events()), len(self.before) + 1)

    def test_pinned_writer_replays_progress_beyond_the_fixed_read_limit(self):
        previous = self.before[-1]
        with self.provider.session() as session, session.transaction() as scope:
            # Include the local identity rows in the same bounded read as the statuses.
            LocalIdentityBootstrap(
                identities=session.local_identity,
                registry=test_journal._registry(session),
                events=session.events,
                transactions=session.transactions,
            ).ensure_in_current_transaction(scope=scope)
            history = session.history.current()
            for _ in range(300):
                session.events.append(
                    event_type=previous.event_type,
                    actor_id=previous.actor_id,
                    source=previous.source,
                    payload=dict(previous.payload),
                )
        self.journal.provider = replace(self.provider, expected_history=history)
        written = self.journal.record_progress(self.progress)
        self.assertEqual(replace(written, revision=None), self.progress)
        with self.assertRaisesRegex(ContextBudgetError, "cannot move backwards"):
            self.journal.record_progress(replace(self.progress, phase="measuring"))
        self.assertEqual(self.journal.read_status(), written)
        self.assertEqual(len(self._events()), len(self.before) + 301)

    def test_saturated_writer_stops_after_two_expiries(self):
        with (
            self._occupied_roots(release_after_first=False) as refused,
            patch.object(adapter_progress, "_execute", wraps=adapter_progress._execute) as body,
            self.assertRaises(ContextProgressAdmissionBusy),
        ):
            self.journal.record_progress(self.progress)
        self.assertEqual(refused.call_count, 2)
        body.assert_not_called()
        self.assertEqual(self._events(), self.before)

    def test_waiting_measurement_cannot_replace_newer_selection_progress(self):
        selected = []

        def select_recent_history():
            selected.append(self.journal.record_progress(replace(self.progress, phase="selecting")))

        with (
            self._occupied_roots(
                release_after_first=True, after_release=select_recent_history
            ) as refused,
            self.assertRaisesRegex(ContextBudgetError, "cannot move backwards"),
        ):
            self.journal.record_progress(replace(self.progress, phase="measuring"))
        refused.assert_called_once()
        self.assertEqual(selected, [self.journal.read_status()])
        self.assertEqual(len(self._events()), len(self.before) + 1)

    def test_writer_retry_keeps_original_history_pin(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.journal._history = replace(history, anchor_id=str(uuid4()), anchor_digest="b" * 64)
        self.journal.provider = replace(self.provider, expected_history=self.journal._history)
        with (
            self._occupied_roots(release_after_first=True) as refused,
            patch.object(
                SQLiteConversationStorageProvider,
                "phase_session",
                autospec=True,
                side_effect=SQLiteConversationStorageProvider.phase_session,
            ) as phases,
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.journal.record_progress(self.progress)
        refused.assert_called_once()
        self.assertEqual(
            [call.kwargs["expected_history"] for call in phases.call_args_list],
            [self.journal._history] * 2,
        )
        self.assertEqual(self._events(), self.before)

    def test_foreign_refusals_and_postentry_errors_are_not_retried(self):
        def write():
            self.journal.record_progress(self.progress)

        with (
            self._occupied_roots(release_after_first=True),
            self.assertRaises(TransactionAdmissionBusy) as expired,
            self.provider.phase_session(),
        ):
            self.fail("The occupied pool admitted a writer.")
        other = SQLiteConnectionOwner(
            self.provider.path, expected_identity=self.provider.expected_identity
        )
        self.addCleanup(other.close)
        self.journal.provider = replace(self.provider, connection_owner=other)
        for error in (
            expired.exception,
            TransactionAdmissionBusy("Physical resource admission wait expired."),
            sqlite3.OperationalError("native checkout failed"),
        ):
            with (
                self.subTest(refusal=error),
                patch.object(
                    SQLiteConversationStorageProvider, "phase_session", side_effect=error
                ) as acquire,
                self.assertRaises(type(error)),
            ):
                write()
            acquire.assert_called_once()
        self.journal.provider = self.provider
        original = SQLiteConversationStorageProvider.phase_session
        with (
            self._occupied_roots(release_after_first=False) as expired_wait,
            patch.object(self.pool, "_root_waiters", deque(object() for _ in range(16))),
            patch.object(
                SQLiteConversationStorageProvider,
                "phase_session",
                autospec=True,
                side_effect=original,
            ) as full,
            self.assertRaisesRegex(TransactionAdmissionBusy, "queue is full"),
        ):
            write()
        full.assert_called_once()
        expired_wait.assert_not_called()
        with (
            self.provider.session(readonly=True),
            patch.object(
                SQLiteConversationStorageProvider,
                "phase_session",
                autospec=True,
                side_effect=original,
            ) as nested,
            self.assertRaises(TransactionScopeError),
        ):
            write()
        nested.assert_called_once()
        with (
            patch.object(adapter_progress, "_execute", side_effect=expired.exception) as body,
            self.assertRaises(TransactionError) as postentry,
        ):
            write()
        body.assert_called_once()
        self.assertIs(type(postentry.exception), TransactionError)
        self.assertIs(postentry.exception.__cause__, expired.exception)
        self.assertEqual(self._events(), self.before)

        @contextmanager
        def unconfirmed_cleanup(provider, **options):
            with original(provider, **options) as owner:
                yield owner
            raise TransactionAdmissionBusy("injected lost cleanup acknowledgement")

        with (
            patch.object(
                SQLiteConversationStorageProvider,
                "phase_session",
                autospec=True,
                side_effect=unconfirmed_cleanup,
            ) as cleanup,
            self.assertRaises(TransactionCommittedCleanupError),
        ):
            write()
        cleanup.assert_called_once()
        self.assertEqual(len(self._events()), len(self.before) + 1)
