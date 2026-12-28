"""Configuration invalidation follows committed events, not ordinary Run traffic."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from threading import Event, Thread, get_ident
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.preparation.changes import (
    ProfilePreparationChangesUnavailable,
    ProfilePreparationChangeTracker,
)
from branespace.data_layer.sqlite.database import manager
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events import profile_preparation_changes as changes
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE as PROFILE_SOURCE,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE as PROFILE_REPLACED,
)
from tests.support.substrate.database import bind_preparation_test_store

_PROFILE = "636b1800-1bd8-4a8f-a484-85b1622bebaa"
_PLUGIN = "ai.fixture.profile_changes"
_PROFILE_KEYS = frozenset({("profile", _PROFILE)})


def _readonly_database(factory, opened=None):
    def readonly(path, **options):
        connection = sqlite3.connect(
            f"{path.as_uri()}?mode=ro",
            uri=True,
            isolation_level=None,
            factory=factory,
            check_same_thread=options.get("check_same_thread", True),
        )
        connection.row_factory = sqlite3.Row
        if opened is not None:
            opened.append(connection)
        return connection

    return patch.object(manager, "connect_readonly_database", readonly)


class ProfilePreparationChangeTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = database_path(self.home)
        self.path.parent.mkdir(parents=True)
        self.database = self.open_writer()
        self.database.execute(
            """CREATE TABLE events (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                id TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL,
                actor_id TEXT,
                source TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT '2026-09-15T00:00:00Z'
            )"""
        )
        bind_preparation_test_store(self, self.home, self.database)
        self.tracker = self.new_tracker()

    def new_tracker(self, **options):
        tracker = ProfilePreparationChangeTracker(self.home, **options)
        self.addCleanup(tracker.close)
        return tracker

    def open_writer(self):
        connection = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(connection.close)
        self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        return connection

    def append(self, event_type, source, payload=None, *, writer=None, raw=None):
        writer = self.database if writer is None else writer
        writer.execute(
            "INSERT INTO events (id,event_type,actor_id,source,payload_json) VALUES (?,?,?,?,?)",
            (
                str(uuid4()),
                event_type,
                "local.node.operator",
                source,
                json.dumps(payload) if raw is None else raw,
            ),
        )

    def profile_changed(self, *, profile_id=_PROFILE, revision="B", writer=None):
        self.append(
            PROFILE_REPLACED,
            PROFILE_SOURCE,
            {"preset_id": profile_id, "revision": revision},
            writer=writer,
        )

    def assert_invalidated(self, batch):
        self.assertTrue(batch.invalidate_all)
        self.assertTrue(batch.reason)
        self.assertTrue(batch.affects(_PROFILE_KEYS))
        self.assertTrue(batch.affects(frozenset({("plugin", _PLUGIN)})))

    def test_missing_cursor_fails_closed_and_supplies_a_new_snapshot(self):
        self.profile_changed()
        batch = changes.read_profile_preparation_changes(self.path)
        self.assert_invalidated(batch)
        self.assertIsNotNone(batch.cursor)
        stable = self.tracker.changes_since(batch.cursor)
        self.assertFalse(stable.invalidate_all)
        self.assertEqual(stable.changed_keys, frozenset())

    def test_replaced_database_with_identical_events_does_not_reuse_cursor(self):
        self.profile_changed()
        cursor = self.tracker.acquire_snapshot()
        replacement = self.path.with_name("replacement.sqlite3")
        with closing(sqlite3.connect(replacement)) as target:
            self.database.backup(target)
        self.database.close()
        replacement.replace(self.path)
        self.assert_invalidated(self.tracker.changes_since(cursor))

    def test_reader_borrows_per_call_across_threads_and_closes_permanently(self):
        original = manager.connect_readonly_database
        opened, returned, local = [], [], {}

        def readonly(path, **options):
            connection = original(path, **options)
            opened.append(connection)
            local[get_ident()] = connection
            return connection

        def assert_returned(connection):
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
            returned.append(connection)

        with patch.object(manager, "connect_readonly_database", readonly):
            cursor = self.tracker.acquire_snapshot()
            assert_returned(local[get_ident()])
            results, errors = [], []

            def read():
                try:
                    results.append(self.tracker.changes_since(cursor))
                    assert_returned(local[get_ident()])
                except Exception as error:
                    errors.append(error)

            threads = [Thread(target=read) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=3)
                self.assertFalse(thread.is_alive())
            closer = Thread(target=self.tracker.close)
            closer.start()
            closer.join(timeout=3)
            self.assertFalse(closer.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 4)
            self.assertEqual(len(opened), 5)
            self.assertEqual(len(returned), 5)
            self.tracker.close()
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                self.tracker.changes_since(cursor)
            self.assertEqual(len(opened), 5)

    def test_close_waits_for_active_read_before_discarding_handle(self):
        cursor = self.tracker.acquire_snapshot()
        entered, release, closing, closed = Event(), Event(), Event(), Event()
        failures = []
        original = changes._read

        def blocked(*args):
            entered.set()
            if not release.wait(timeout=3):
                raise AssertionError("read was not released")
            return original(*args)

        def read():
            try:
                self.tracker.changes_since(cursor)
            except Exception as error:
                failures.append(error)

        def close():
            closing.set()
            self.tracker.close()
            closed.set()

        with patch.object(changes, "_read", blocked):
            reader, closer = Thread(target=read), Thread(target=close)
            reader.start()
            try:
                self.assertTrue(entered.wait(timeout=3))
                closer.start()
                self.assertTrue(closing.wait(timeout=3))
                self.assertFalse(closed.is_set())
            finally:
                release.set()
                reader.join(timeout=3)
                if closer.ident is not None:
                    closer.join(timeout=3)
            self.assertFalse(reader.is_alive())
            self.assertFalse(closer.is_alive())
        self.assertEqual(failures, [])
        self.assertTrue(closed.is_set())

    def test_rollback_failure_discards_handle_and_next_read_reopens(self):
        opened = []

        class FailedRollback(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                if sql == "ROLLBACK":
                    raise sqlite3.OperationalError("fixture rollback unavailable")
                return super().execute(sql, parameters)

        with (
            _readonly_database(FailedRollback, opened),
            self.assertRaises(ProfilePreparationChangesUnavailable),
        ):
            self.tracker.acquire_snapshot()
        with self.assertRaises(sqlite3.ProgrammingError):
            opened[0].execute("SELECT 1")
        cursor = self.tracker.acquire_snapshot()
        self.profile_changed()
        self.assertEqual(self.tracker.changes_since(cursor).changed_keys, _PROFILE_KEYS)

    def test_interrupted_snapshot_control_closes_handle_and_preserves_interrupt(self):
        opened = []
        interrupted_sql = "BEGIN"

        class InterruptedControl(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                if sql == interrupted_sql:
                    if sql == "BEGIN":
                        super().execute(sql, parameters)
                    raise KeyboardInterrupt
                return super().execute(sql, parameters)

        for interrupted_sql in ("BEGIN", "ROLLBACK"):
            tracker = self.new_tracker()
            with (
                self.subTest(sql=interrupted_sql),
                _readonly_database(InterruptedControl, opened),
                self.assertRaises(KeyboardInterrupt),
            ):
                tracker.acquire_snapshot()
            with self.assertRaises(sqlite3.ProgrammingError):
                opened[-1].execute("SELECT 1")
            self.assertEqual(tracker.acquire_snapshot().sequence, 0)


if __name__ == "__main__":
    unittest.main()
