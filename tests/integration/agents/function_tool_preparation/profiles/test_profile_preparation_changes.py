"""Configuration invalidation follows committed events, not ordinary Run traffic."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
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
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE
from tests.support.substrate.database import bind_preparation_test_store

_PROFILE = "636b1800-1bd8-4a8f-a484-85b1622bebaa"
_OTHER_PROFILE = "434c9661-839c-4a0c-b541-9853903c682b"
_CONNECTION = "c41c257f-96cb-4ea2-9a23-0566d624715e"
_PLUGIN = "ai.fixture.profile_changes"
_CONNECTION_TYPE = "ai.fixture.connection"
_PROFILE_KEYS = frozenset({("profile", _PROFILE)})


class ProfilePreparationChangeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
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

    def run_created(self, *, writer=None):
        self.append("kernel.run.created", "kernel.runtime", {"run_id": str(uuid4())}, writer=writer)

    def assert_invalidated(self, batch):
        self.assertTrue(batch.invalidate_all)
        self.assertTrue(batch.reason)
        self.assertTrue(batch.affects(_PROFILE_KEYS))
        self.assertTrue(batch.affects(frozenset({("plugin", _PLUGIN)})))

    def test_initial_snapshot_is_usable_and_unchanged_read_is_empty(self):
        cursor = self.tracker.acquire_snapshot()
        before = self.database.total_changes
        batch = self.tracker.changes_since(cursor)
        self.assertFalse(batch.invalidate_all)
        self.assertEqual(batch.changed_keys, frozenset())
        self.assertEqual(batch.cursor, cursor)
        self.assertFalse(batch.affects(_PROFILE_KEYS))
        self.assertEqual(self.database.total_changes, before)

    def test_only_the_changed_profile_is_invalidated_and_runs_are_ignored(self):
        cursor = self.tracker.acquire_snapshot()
        self.profile_changed(profile_id=_OTHER_PROFILE)
        self.run_created()
        batch = self.tracker.changes_since(cursor)
        self.assertFalse(batch.invalidate_all)
        self.assertEqual(batch.changed_keys, frozenset({("profile", _OTHER_PROFILE)}))
        self.assertFalse(batch.affects(_PROFILE_KEYS))
        self.assertNotEqual(batch.cursor, cursor)
        self.profile_changed()
        changed = self.tracker.changes_since(batch.cursor)
        self.assertEqual(changed.changed_keys, _PROFILE_KEYS)
        self.assertTrue(changed.affects(_PROFILE_KEYS))

    def test_configuration_event_families_report_exact_dependency_keys(self):
        cases = (
            (
                PLUGIN_DISABLED_EVENT_TYPE,
                PLUGIN_EVENT_SOURCE,
                {"plugin_id": _PLUGIN},
                frozenset({("plugin", _PLUGIN), ("plugin_runtime", _PLUGIN)}),
            ),
            (
                PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                PLUGIN_SETTINGS_EVENT_SOURCE,
                {"plugin_id": _PLUGIN},
                frozenset({("plugin", _PLUGIN)}),
            ),
            (
                CONNECTION_UPDATED_EVENT_TYPE,
                CONNECTION_EVENT_SOURCE,
                {"connection_id": _CONNECTION},
                frozenset({("connection", _CONNECTION)}),
            ),
            (
                CONNECTION_DEFAULT_SET_EVENT_TYPE,
                CONNECTION_EVENT_SOURCE,
                {"connection_type_id": _CONNECTION_TYPE, "connection_id": _CONNECTION},
                frozenset({("connection_type", _CONNECTION_TYPE)}),
            ),
            (
                SETTING_EVENT_TYPE,
                SETTING_EVENT_SOURCE,
                {
                    "scope_type": "app",
                    "scope_id": "agentic_engine",
                    "key": "run_defaults.v1",
                    "value": {"action_limit": 16},
                },
                frozenset({("run_defaults", "agentic_engine")}),
            ),
        )
        for event_type, source, payload, expected in cases:
            with self.subTest(event_type=event_type):
                cursor = self.tracker.acquire_snapshot()
                self.append(event_type, source, payload)
                batch = self.tracker.changes_since(cursor)
                self.assertFalse(batch.invalidate_all)
                self.assertEqual(batch.changed_keys, expected)
                self.assertTrue(batch.affects(expected))
                self.assertFalse(batch.affects(_PROFILE_KEYS))

    def test_a_to_b_to_a_still_invalidates_even_when_the_value_returns(self):
        self.profile_changed(revision="A")
        cursor = self.tracker.acquire_snapshot()
        self.profile_changed(revision="B")
        self.profile_changed(revision="A")
        batch = self.tracker.changes_since(cursor)
        self.assertFalse(batch.invalidate_all)
        self.assertEqual(batch.changed_keys, _PROFILE_KEYS)
        self.assertNotEqual(batch.cursor, cursor)

    def test_other_connection_commits_are_visible_but_rollback_is_not(self):
        cursor = self.tracker.acquire_snapshot()
        writer = self.open_writer()
        writer.execute("BEGIN IMMEDIATE")
        self.profile_changed(writer=writer)
        pending = self.tracker.changes_since(cursor)
        self.assertFalse(pending.invalidate_all)
        self.assertEqual(pending.changed_keys, frozenset())
        self.assertEqual(pending.cursor, cursor)
        writer.rollback()
        self.assertEqual(self.tracker.changes_since(cursor).cursor, cursor)
        writer.execute("BEGIN IMMEDIATE")
        self.profile_changed(writer=writer)
        writer.commit()
        committed = self.tracker.changes_since(cursor)
        self.assertFalse(committed.invalidate_all)
        self.assertEqual(committed.changed_keys, _PROFILE_KEYS)

    def test_missing_cursor_fails_closed_and_supplies_a_new_snapshot(self):
        self.profile_changed()
        batch = changes.read_profile_preparation_changes(self.path)
        self.assert_invalidated(batch)
        self.assertIsNotNone(batch.cursor)
        stable = self.tracker.changes_since(batch.cursor)
        self.assertFalse(stable.invalidate_all)
        self.assertEqual(stable.changed_keys, frozenset())

    def test_head_rollback_and_missing_cursor_event_fail_closed(self):
        self.profile_changed()
        cursor = self.tracker.acquire_snapshot()
        self.database.execute("DELETE FROM events")
        self.assert_invalidated(self.tracker.changes_since(cursor))
        self.run_created()
        self.assert_invalidated(self.tracker.changes_since(cursor))

    def test_replaced_database_with_identical_events_does_not_reuse_cursor(self):
        self.profile_changed()
        cursor = self.tracker.acquire_snapshot()
        replacement = self.path.with_name("replacement.sqlite3")
        target = sqlite3.connect(replacement)
        try:
            self.database.backup(target)
        finally:
            target.close()
        self.database.close()
        replacement.replace(self.path)
        self.assert_invalidated(self.tracker.changes_since(cursor))

    def test_overflow_fails_closed_instead_of_skipping_the_unread_tail(self):
        tracker = self.new_tracker(max_events=2)
        cursor = tracker.acquire_snapshot()
        self.profile_changed(profile_id=_OTHER_PROFILE, revision="A")
        self.profile_changed(profile_id=_OTHER_PROFILE, revision="B")
        self.profile_changed()
        batch = tracker.changes_since(cursor)
        self.assert_invalidated(batch)

    def test_more_than_512_ordinary_run_events_do_not_overflow_configuration_changes(self):
        cursor = self.tracker.acquire_snapshot()
        for _ in range(513):
            self.run_created()
        self.profile_changed()
        batch = self.tracker.changes_since(cursor)
        self.assertFalse(batch.invalidate_all)
        self.assertEqual(batch.changed_keys, _PROFILE_KEYS)
        stable = self.tracker.changes_since(batch.cursor)
        self.assertFalse(stable.invalidate_all)
        self.assertEqual(stable.changed_keys, frozenset())

    def test_changed_event_identity_at_cursor_fails_closed(self):
        self.profile_changed()
        cursor = self.tracker.acquire_snapshot()
        self.database.execute("UPDATE events SET id=?", (str(uuid4()),))
        self.run_created()
        self.assert_invalidated(self.tracker.changes_since(cursor))

    def test_runtime_filter_ignores_many_profile_and_settings_changes_but_checks_cursor(self):
        tracker = self.new_tracker(runtime_only=True)
        cursor = tracker.acquire_snapshot()
        for _ in range(513):
            self.profile_changed()
            self.append(
                PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                PLUGIN_SETTINGS_EVENT_SOURCE,
                {"plugin_id": _PLUGIN},
            )
        batch = tracker.changes_since(cursor)
        self.assertFalse(batch.invalidate_all)
        self.assertEqual(batch.changed_keys, frozenset())
        self.assertGreater(batch.cursor.sequence, cursor.sequence)
        self.assertEqual(tracker.changes_since(batch.cursor).changed_keys, frozenset())
        self.database.execute(
            "UPDATE events SET id=? WHERE sequence=?",
            (str(uuid4()), batch.cursor.sequence),
        )
        self.assert_invalidated(tracker.changes_since(batch.cursor))

    def test_runtime_filter_observes_lifecycle_after_many_profile_changes_and_unknown_events(self):
        tracker = self.new_tracker(runtime_only=True)
        cursor = tracker.acquire_snapshot()
        for _ in range(513):
            self.profile_changed()
        self.append(PLUGIN_DISABLED_EVENT_TYPE, PLUGIN_EVENT_SOURCE, {"plugin_id": _PLUGIN})
        batch = tracker.changes_since(cursor)
        self.assertFalse(batch.invalidate_all)
        self.assertEqual(
            batch.changed_keys,
            frozenset({("plugin", _PLUGIN), ("plugin_runtime", _PLUGIN)}),
        )
        for event_type, source in (
            ("kernel.plugin.unknown", PLUGIN_EVENT_SOURCE),
            (PLUGIN_DISABLED_EVENT_TYPE, "wrong.source"),
        ):
            with self.subTest(event_type=event_type, source=source):
                cursor = tracker.acquire_snapshot()
                self.append(event_type, source, {"plugin_id": _PLUGIN})
                self.assert_invalidated(tracker.changes_since(cursor))

    def test_unreadable_event_schema_fails_closed(self):
        cursor = self.tracker.acquire_snapshot()
        self.database.execute("DROP TABLE events")
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            self.tracker.changes_since(cursor)

    def test_malformed_configuration_payload_or_source_invalidates_all(self):
        cases = (
            (PROFILE_SOURCE, "{"),
            (PROFILE_SOURCE, "[]"),
            (PROFILE_SOURCE, "{}"),
            (PROFILE_SOURCE, '{"preset_id":17}'),
            (PROFILE_SOURCE, '{"preset_id":""}'),
            (PROFILE_SOURCE, '{"preset_id":"a","preset_id":"b"}'),
            ("wrong.source", json.dumps({"preset_id": _PROFILE})),
        )
        for source, raw in cases:
            with self.subTest(source=source, raw=raw):
                cursor = self.tracker.acquire_snapshot()
                self.append(PROFILE_REPLACED, source, raw=raw)
                self.assert_invalidated(self.tracker.changes_since(cursor))

    def test_read_snapshot_does_not_skip_a_commit_between_head_and_suffix(self):
        self.run_created()
        cursor = self.tracker.acquire_snapshot()
        self.profile_changed(profile_id=_OTHER_PROFILE)
        writer = self.open_writer()
        committed = []
        owner = self

        class CommitAfterFirstEventRead(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                result = super().execute(sql, parameters)
                if (
                    not committed
                    and sql.lstrip().upper().startswith("SELECT")
                    and "events" in sql.lower()
                ):
                    committed.append(True)
                    owner.profile_changed(writer=writer)
                return result

        def readonly(path, **options):
            connection = sqlite3.connect(
                f"{path.as_uri()}?mode=ro",
                uri=True,
                isolation_level=None,
                factory=CommitAfterFirstEventRead,
                check_same_thread=options.get("check_same_thread", True),
            )
            connection.row_factory = sqlite3.Row
            return connection

        tracker = self.new_tracker()
        with patch.object(manager, "connect_readonly_database", readonly):
            first = tracker.changes_since(cursor)
        self.assertEqual(committed, [True])
        self.assertFalse(first.invalidate_all)
        self.assertEqual(first.changed_keys, frozenset({("profile", _OTHER_PROFILE)}))
        following = tracker.changes_since(first.cursor)
        self.assertFalse(following.invalidate_all)
        self.assertEqual(following.changed_keys, _PROFILE_KEYS)

    def test_same_head_reads_namespace_and_frontier_without_retaining_snapshot(self):
        for empty in (True, False):
            if not empty:
                self.run_created()
            cursor = self.tracker.acquire_snapshot()
            queries, closed = [], []

            class ObservedRead(sqlite3.Connection):
                def close(self, closed=closed):
                    closed.append((self.in_transaction, self.total_changes))
                    super().close()

            def readonly(path, queries=queries, **options):
                connection = sqlite3.connect(
                    f"{path.as_uri()}?mode=ro",
                    uri=True,
                    isolation_level=None,
                    factory=ObservedRead,
                )
                connection.row_factory = sqlite3.Row
                connection.set_trace_callback(queries.append)
                return connection

            with patch.object(manager, "connect_readonly_database", readonly):
                for index in range(3):
                    self.assertEqual(self.tracker.changes_since(cursor).cursor, cursor)
                    self.assertEqual(closed, [(False, 0)] * (index + 1))
            self.assertEqual(sum(sql.startswith("SELECT ") for sql in queries), 6)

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
            self.assertTrue(entered.wait(timeout=3))
            closer.start()
            self.assertTrue(closing.wait(timeout=3))
            self.assertFalse(closed.is_set())
            release.set()
            reader.join(timeout=3)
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

        def readonly(path, **options):
            connection = sqlite3.connect(
                f"{path.as_uri()}?mode=ro",
                uri=True,
                isolation_level=None,
                factory=FailedRollback,
                check_same_thread=options.get("check_same_thread", True),
            )
            connection.row_factory = sqlite3.Row
            opened.append(connection)
            return connection

        with (
            patch.object(manager, "connect_readonly_database", readonly),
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

        def readonly(path, **options):
            connection = sqlite3.connect(
                f"{path.as_uri()}?mode=ro",
                uri=True,
                isolation_level=None,
                factory=InterruptedControl,
                check_same_thread=options.get("check_same_thread", True),
            )
            connection.row_factory = sqlite3.Row
            opened.append(connection)
            return connection

        for interrupted_sql in ("BEGIN", "ROLLBACK"):
            tracker = self.new_tracker()
            with (
                self.subTest(sql=interrupted_sql),
                patch.object(manager, "connect_readonly_database", readonly),
                self.assertRaises(KeyboardInterrupt),
            ):
                tracker.acquire_snapshot()
            with self.assertRaises(sqlite3.ProgrammingError):
                opened[-1].execute("SELECT 1")
            self.assertEqual(tracker.acquire_snapshot().sequence, 0)

    def test_replacement_discards_old_handle_before_observing_replacement_commits(self):
        self.profile_changed()
        opened = []
        original = manager.connect_readonly_database

        def readonly(path, **options):
            connection = original(path, **options)
            opened.append(connection)
            return connection

        with patch.object(manager, "connect_readonly_database", readonly):
            cursor = self.tracker.acquire_snapshot()
        previous = opened[-1]
        with self.assertRaises(sqlite3.ProgrammingError):
            previous.execute("SELECT 1")
        replacement = self.path.with_name("replacement.sqlite3")
        target = sqlite3.connect(replacement)
        try:
            self.database.backup(target)
        finally:
            target.close()
        self.database.close()
        replacement.replace(self.path)
        with patch.object(manager, "connect_readonly_database", readonly):
            changed = self.tracker.changes_since(cursor)
        self.assertIsNot(opened[-1], previous)
        with self.assertRaises(sqlite3.ProgrammingError):
            opened[-1].execute("SELECT 1")
        self.assertEqual(changed.reason, "database_changed")
        self.database = self.open_writer()
        self.profile_changed()
        self.assertEqual(self.tracker.changes_since(changed.cursor).changed_keys, _PROFILE_KEYS)


if __name__ == "__main__":
    unittest.main()
