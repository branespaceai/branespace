"""Disposable real SQLite migration and transactional projection proof.

Native engines have their own explicitly provisioned checks; these tests do not
claim native SQL conformance by substituting SQLite for another engine.
"""

import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from branespace.data_layer.sqlite.database.manager import load_migrations, run_migrations
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    SQLiteMessageRelevanceSource,
)
from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def append_message(connection, number, *, conversation="conversation"):
    connection.execute(
        "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
        (
            f"event-{number}",
            "kernel.conversation.turn.accepted",
            "kernel.conversation.runtime",
            json.dumps(
                dict(
                    submitted_message_id=f"message-{number}",
                    conversation_id=conversation,
                    turn_id=f"turn-{number}",
                    submitted_content_object_id=f"content-{number}",
                )
            ),
        ),
    )


def state(connection):
    row = connection.execute(
        "SELECT eligible_count,projection_revision FROM conversation_relevance_state WHERE singleton=1"
    ).fetchone()
    return None if row is None else tuple(row)


class SQLiteMessageCardinalityTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.directory) / "disposable.sqlite3"
        self.db = self.connect()
        migrations = load_migrations()
        end = next(
            index
            for index, migration in enumerate(migrations)
            if migration.name == "message_source_state"
        )
        self.migrations = migrations[: end + 1]
        run_migrations(self.db, self.migrations[:-1])

    def connect(self):
        connection = sqlite3.connect(self.path, isolation_level=None, timeout=2)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(connection.close)
        return connection

    def migrate(self):
        before = tuple(
            tuple(row)
            for row in self.db.execute("SELECT * FROM kernel_migrations ORDER BY version")
        )
        self.assertEqual(run_migrations(self.db, self.migrations), 1)
        after = tuple(
            tuple(row)
            for row in self.db.execute("SELECT * FROM kernel_migrations ORDER BY version")
        )
        self.assertEqual(after[:-1], before)

    def assert_coherent(self, connection):
        count, revision = state(connection)
        self.assertEqual(
            count,
            connection.execute(
                "SELECT COUNT(*) FROM conversation_relevance_messages WHERE eligible=1"
            ).fetchone()[0],
        )
        self.assertGreaterEqual(revision, 0)

    def test_existing_data_backfill_and_fresh_install(self):
        for number in range(5):
            append_message(self.db, number)
        self.db.execute(
            "UPDATE conversation_relevance_messages SET eligible=0 WHERE message_id='message-1'"
        )
        head = tuple(
            self.db.execute(
                "SELECT MAX(corpus_revision),MAX(source_event_sequence) FROM conversation_relevance_changes"
            ).fetchone()
        )
        self.migrate()
        self.assertEqual(state(self.db), (4, 0))
        source = SQLiteMessageRelevanceSource(self.db)
        self.assertEqual(source.current_revision(), head)
        self.assertEqual(source.count(), 4)
        with closing(sqlite3.connect(":memory:")) as fresh:
            fresh.row_factory = sqlite3.Row
            run_migrations(fresh, self.migrations)
            self.assertEqual(state(fresh), (0, 0))

    def test_forward_insert_guards_reject_replacement_and_repair_old_count(self):
        self.migrate()
        append_message(self.db, 1)
        self.db.execute(
            "INSERT OR REPLACE INTO conversation_relevance_messages "
            "SELECT * FROM conversation_relevance_messages WHERE message_id='message-1'"
        )
        self.assertEqual(state(self.db), (2, 2))
        run_migrations(self.db, load_migrations())
        self.assertEqual(state(self.db), (1, 3))
        original = tuple(self.db.execute("SELECT * FROM events").fetchone())
        original_changes = tuple(
            tuple(row)
            for row in self.db.execute(
                "SELECT * FROM conversation_relevance_changes ORDER BY corpus_revision"
            )
        )
        self.db.set_authorizer(runtime_authorizer)
        for statement in (
            "INSERT OR REPLACE INTO conversation_relevance_messages "
            "SELECT * FROM conversation_relevance_messages WHERE message_id='message-1'",
            "INSERT OR REPLACE INTO events(sequence,id,event_type,actor_id,source,payload_json,created_at) "
            "SELECT sequence,id,'test.replaced',actor_id,source,'{}',created_at FROM events",
            "INSERT OR IGNORE INTO events(sequence,id,event_type,actor_id,source,payload_json,created_at) "
            "SELECT sequence,id,event_type,actor_id,source,payload_json,created_at FROM events",
        ):
            with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(statement)
        self.assertEqual(tuple(self.db.execute("SELECT * FROM events").fetchone()), original)
        self.assertEqual(
            tuple(
                tuple(row)
                for row in self.db.execute(
                    "SELECT * FROM conversation_relevance_changes ORDER BY corpus_revision"
                )
            ),
            original_changes,
        )
        self.assertEqual(state(self.db), (1, 3))
        append_message(self.db, 2)
        self.db.execute(
            "UPDATE conversation_relevance_messages SET eligible=0 WHERE message_id='message-1'"
        )
        self.assert_coherent(self.db)

    def test_forward_guard_rejects_update_replace_identity_relocation(self):
        self.migrate()
        append_message(self.db, 1)
        append_message(self.db, 2)
        self.db.execute("BEGIN")
        self.db.execute("DELETE FROM conversation_relevance_changes")
        self.db.execute(
            "UPDATE OR REPLACE conversation_relevance_messages SET message_id='message-2' "
            "WHERE message_id='message-1'"
        )
        self.assertEqual(state(self.db), (2, 3))
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM conversation_relevance_messages").fetchone()[0],
            1,
        )
        self.db.execute("ROLLBACK")
        run_migrations(self.db, load_migrations())
        self.db.set_authorizer(runtime_authorizer)
        self.db.execute("BEGIN")
        self.db.execute("DELETE FROM conversation_relevance_changes")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "identity is immutable"):
            self.db.execute(
                "UPDATE OR REPLACE conversation_relevance_messages SET message_id='message-2' "
                "WHERE message_id='message-1'"
            )
        self.assertEqual(state(self.db), (2, 2))
        self.assert_coherent(self.db)
        self.db.execute("ROLLBACK")

    def test_runtime_canonical_and_bulk_eligibility_updates_rollback_and_savepoint(self):
        self.migrate()
        self.db.set_authorizer(runtime_authorizer)
        for number in range(8):
            append_message(self.db, number)
        source = SQLiteMessageRelevanceSource(self.db)
        head = source.current_revision()
        self.db.execute("BEGIN")
        self.db.execute("UPDATE conversation_relevance_messages SET eligible=0")
        self.assertEqual(source.count(), 0)
        self.assertEqual(source.current_revision(), head)
        self.db.execute("SAVEPOINT inner_change")
        self.db.execute("UPDATE conversation_relevance_messages SET eligible=1")
        self.assertEqual(source.count(), 8)
        self.db.execute("ROLLBACK TO inner_change")
        self.assertEqual(source.count(), 0)
        self.db.execute("ROLLBACK")
        self.assertEqual(state(self.db), (8, 8))
        self.db.execute("UPDATE conversation_relevance_messages SET eligible=0")
        self.assertEqual(state(self.db), (0, 16))
        self.assert_coherent(self.db)

    def test_runtime_cannot_tamper_and_missing_state_blocks_reads_and_mutations(self):
        self.migrate()
        append_message(self.db, 1)
        self.db.set_authorizer(runtime_authorizer)
        for sql in (
            "UPDATE conversation_relevance_state SET eligible_count=9",
            "DELETE FROM conversation_relevance_state",
            "INSERT OR REPLACE INTO conversation_relevance_state VALUES(1,9,9)",
        ):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                self.db.execute(sql)
        self.db.set_authorizer(None)
        self.db.execute("DELETE FROM conversation_relevance_state")
        self.db.set_authorizer(runtime_authorizer)
        with self.assertRaises(CoreStorageUnavailable):
            SQLiteMessageRelevanceSource(self.db).count()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "state is unavailable"):
            self.db.execute("UPDATE conversation_relevance_messages SET eligible=0")
        self.assertEqual(
            self.db.execute("SELECT eligible FROM conversation_relevance_messages").fetchone()[0], 1
        )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "state is unavailable"):
            append_message(self.db, 2)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)

    def test_old_snapshot_keeps_its_own_count_then_next_snapshot_sees_commit(self):
        self.migrate()
        self.db.execute("PRAGMA journal_mode=WAL")
        append_message(self.db, 1)
        old = self.connect()
        source = SQLiteMessageRelevanceSource(old)
        old.execute("BEGIN")
        self.assertEqual(source.count(), 1)
        self.db.execute("UPDATE conversation_relevance_messages SET eligible=0")
        self.assertEqual(source.count(), 1)
        old.execute("ROLLBACK")
        self.assertEqual(source.count(), 0)

    def test_two_independent_runtime_writers_have_no_lost_increment(self):
        self.migrate()
        barrier = Barrier(2)

        def write(offset):
            with closing(sqlite3.connect(self.path, isolation_level=None, timeout=2)) as connection:
                connection.execute("PRAGMA foreign_keys=ON")
                connection.set_authorizer(runtime_authorizer)
                barrier.wait(timeout=2)
                for number in range(offset, offset + 20):
                    append_message(connection, number)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(write, 0)
            second = pool.submit(write, 20)
            first.result(timeout=5)
            second.result(timeout=5)
        self.assertEqual(state(self.db), (40, 40))
        self.assert_coherent(self.db)

    def test_native_backup_preserves_projection_with_source_and_future_triggers(self):
        self.migrate()
        append_message(self.db, 1)
        self.db.execute("UPDATE conversation_relevance_messages SET eligible=0")
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as restored:
            restored.row_factory = sqlite3.Row
            self.db.backup(restored)
            self.assertEqual(state(restored), state(self.db))
            self.assert_coherent(restored)
            restored.set_authorizer(runtime_authorizer)
            append_message(restored, 2)
            self.assertEqual(SQLiteMessageRelevanceSource(restored).count(), 1)
            self.assertEqual(SQLiteMessageRelevanceSource(self.db).count(), 0)

    def test_delete_and_revision_overflow_are_atomic(self):
        self.migrate()
        append_message(self.db, 1)
        self.db.set_authorizer(runtime_authorizer)
        self.db.execute("BEGIN")
        self.db.execute("DELETE FROM conversation_relevance_changes")
        self.db.execute("DELETE FROM conversation_relevance_messages")
        self.assertEqual(state(self.db), (0, 2))
        self.db.execute("ROLLBACK")
        self.assertEqual(state(self.db), (1, 1))
        self.db.set_authorizer(None)
        self.db.execute("BEGIN")
        self.db.execute(
            "UPDATE conversation_relevance_state SET projection_revision=9223372036854775807"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE conversation_relevance_messages SET eligible=0")
        self.db.execute("ROLLBACK")
        self.assertEqual(state(self.db), (1, 1))
        self.assert_coherent(self.db)

    def test_runtime_fact_read_work_does_not_scale_with_message_rows(self):
        self.migrate()
        source = SQLiteMessageRelevanceSource(self.db)

        def steps():
            work = 0

            def tick():
                nonlocal work
                work += 1
                return 0

            self.db.set_progress_handler(tick, 1)
            try:
                source.count()
            finally:
                self.db.set_progress_handler(None, 0)
            return work

        append_message(self.db, 0)
        initial = steps()
        for number in range(1, 200):
            append_message(self.db, number)
        self.assertEqual(source.count(), 200)
        self.assertLessEqual(steps(), initial)
