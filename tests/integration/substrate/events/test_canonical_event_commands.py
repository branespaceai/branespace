"""Fixed single-event commands over each actual selected Core adapter."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.kernel.ports.substrate.events import CanonicalEventAppend
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class CanonicalEventCommandContract:
    def selected(self):
        provider = self.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(session.admitted_history)
        return provider, history

    def events(self, provider):
        with provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=("fixture.canonical.append",))


class SQLiteCanonicalEventCommandTests(CanonicalEventCommandContract, unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.home = initialized_home(Path(directory))
        self.selected_provider = sqlite_storage_provider(self.home)

    def provider(self):
        return self.selected_provider

    def test_two_closed_appends_wait_before_checkout_and_leave_room_for_a_snapshot(self):
        import sqlite3
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import closing

        from branespace.data_layer.sqlite.transactions import write_queue
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

        provider, history = self.selected()
        resources = SQLiteConnectionOwner(provider.path, expected_history=history)
        self.addCleanup(resources.close)
        provider = replace(provider, expected_history=history, connection_owner=resources)
        event_type = "fixture.canonical.append"

        def append(index):
            command = CanonicalEventAppend(history, event_type, None, "fixture", {"index": index})
            return provider.append_canonical_event(command)

        key = str(provider.path.resolve())
        native_queue = write_queue._registry
        physical_queue = resources._owner._condition
        with (
            closing(sqlite3.connect(provider.path, isolation_level=None)) as holder,
            ThreadPoolExecutor(max_workers=2) as workers,
        ):
            holder.execute("BEGIN IMMEDIATE")
            try:
                first = workers.submit(append, 1)
                with native_queue.condition:
                    self.assertTrue(
                        native_queue.condition.wait_for(
                            lambda: key in native_queue.entries, timeout=2
                        )
                    )
                second = workers.submit(append, 2)
                with physical_queue:
                    self.assertTrue(
                        physical_queue.wait_for(
                            lambda: resources.state().root_waiters == 1, timeout=2
                        )
                    )
                    self.assertEqual((resources.state().roots, resources.state().owned), (1, 1))
                with (
                    provider.session(readonly=True, wait_for_locks=False) as session,
                    session.read_snapshot(),
                ):
                    self.assertEqual(
                        session.events.list_events_by_type(event_types=(event_type,)), ()
                    )
                    self.assertEqual(resources.state().root_waiters, 1)
                self.assertFalse(first.done() or second.done())
            finally:
                holder.execute("ROLLBACK")
            receipts = tuple(future.result(timeout=5) for future in (first, second))

        self.assertEqual(self.events(provider), receipts)
        self.assertEqual([receipt.payload["index"] for receipt in receipts], [1, 2])
        self.assertLess(receipts[0].sequence, receipts[1].sequence)
        with native_queue.condition:
            self.assertNotIn(key, native_queue.entries)
        state = resources.state()
        self.assertEqual((state.active, state.root_waiters, state.cleanup_failures), (0, 0, 0))
