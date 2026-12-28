import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Barrier, Event
from unittest.mock import Mock, patch

from branespace.data_layer.common.agent_custody.context_journal import progress as adapter_progress
from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.kernel.domain.model_context.compaction import CompactionProgress
from branespace.kernel.ports.models.context_journal import ContextProgressAdmissionBusy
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
