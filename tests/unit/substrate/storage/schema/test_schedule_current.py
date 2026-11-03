"""Protected current schedule facts preserve canonical selection and rollback."""

import json
import sqlite3
import unittest
from contextlib import closing
from uuid import uuid4

from branespace.data_layer.sqlite.database.manager import load_migrations
from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer


class ScheduleCurrentSchemaTests(unittest.TestCase):
    def connection(self, *, migrated=True):
        db = sqlite3.connect(":memory:", isolation_level=None)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(
            "CREATE TABLE events (id TEXT UNIQUE NOT NULL,sequence INTEGER PRIMARY KEY,"
            "event_type TEXT NOT NULL,source TEXT,actor_id TEXT,payload_json TEXT NOT NULL)"
        )
        if migrated:
            self.migrate(db)
        return db

    @staticmethod
    def migrate(db):
        migration = next(
            item for item in load_migrations() if item.name == "schedule_current_heads"
        )
        db.executescript(migration.sql)

    @staticmethod
    def append(db, key, sequence, *, kind="schedule", state="active", **values):
        event_id = str(uuid4())
        payload = {
            f"{kind}_id": key,
            "state": state,
            "next_at" if kind == "schedule" else "due_at": "2026-10-31T12:00:00.000Z",
            **values,
        }
        db.execute(
            "INSERT INTO events VALUES (?,?,?,'fixture.wrong_source','fixture.wrong_actor',?)",
            (event_id, sequence, "kernel.scheduling." + kind, json.dumps(payload)),
        )
        return event_id

    @staticmethod
    def rows(db):
        return db.execute(
            "SELECT kind,record_key,latest_event_id,event_sequence,state "
            "FROM scheduled_current_events ORDER BY kind,record_key"
        ).fetchall()

    def test_backfill_uses_sequence_and_retains_wrong_authority_for_rejection(self):
        with closing(self.connection(migrated=False)) as db:
            key = str(uuid4())
            newest = self.append(db, key, 30, revision=1)
            self.append(db, key, 10, state="paused", revision=999)
            occurrence = self.append(db, key, 20, kind="occurrence", state="running")
            self.migrate(db)
            self.assertEqual(
                self.rows(db),
                [
                    ("occurrence", json.dumps(key), occurrence, 20, "running"),
                    ("schedule", json.dumps(key), newest, 30, "active"),
                ],
            )

    def test_native_insert_and_savepoint_rollback_preserve_exact_head(self):
        with closing(self.connection()) as db:
            key = str(uuid4())
            first = self.append(db, key, 1)
            db.execute("BEGIN")
            db.execute("SAVEPOINT mutation")
            self.append(db, key, 3, state="paused")
            self.assertEqual(self.rows(db)[0][3:], (3, "paused"))
            db.execute("ROLLBACK TO mutation")
            db.execute("RELEASE mutation")
            self.assertEqual(self.rows(db), [("schedule", json.dumps(key), first, 1, "active")])
            self.append(db, key, 4, state="completed")
            db.execute("ROLLBACK")
            self.assertEqual(self.rows(db)[0][2], first)

    def test_out_of_order_native_insert_cannot_rewind_current_event(self):
        with closing(self.connection()) as db:
            key = str(uuid4())
            current = self.append(db, key, 50)
            self.append(db, key, 2, state="paused")
            self.assertEqual(self.rows(db)[0][2], current)

    def test_runtime_protects_head_but_allows_event_trigger(self):
        with closing(self.connection()) as db:
            db.set_authorizer(runtime_authorizer)
            key = str(uuid4())
            self.append(db, key, 1)
            current = self.append(db, key, 2, state="paused")
            for sql in (
                "DELETE FROM scheduled_current_events",
                "UPDATE scheduled_current_events SET state='active'",
                "INSERT INTO scheduled_current_events SELECT * FROM scheduled_current_events",
            ):
                with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                    db.execute(sql)
            self.assertEqual(self.rows(db)[0][2], current)

    def test_missing_existing_head_cannot_be_silently_recreated(self):
        with closing(self.connection()) as db:
            key = str(uuid4())
            self.append(db, key, 1)
            db.execute("DELETE FROM scheduled_current_events")
            with self.assertRaises(sqlite3.IntegrityError):
                self.append(db, key, 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)
            self.assertEqual(self.rows(db), [])

    def test_malformed_key_values_are_not_hidden_or_collapsed_into_valid_identity(self):
        with closing(self.connection()) as db:
            for number, key in enumerate((None, "null", 0, "0", "", [], {}), 1):
                self.append(db, key, number)
            self.assertEqual(len(self.rows(db)), 7)

    def test_terminal_history_uses_index_without_scanning_every_head(self):
        with closing(self.connection()) as db:
            for sequence in range(1, 514):
                self.append(db, str(uuid4()), sequence, kind="occurrence", state="completed")
            active = self.append(db, str(uuid4()), 514, kind="occurrence", state="running")
            sql = (
                "SELECT latest_event_id FROM scheduled_current_events "
                "WHERE kind='occurrence' AND state IN ('claimed','running')"
            )
            plans = " ".join(row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql))
            self.assertIn("scheduled_current_selection", plans)
            self.assertNotIn("SCAN", plans)
            self.assertEqual(db.execute(sql).fetchall(), [(active,)])
