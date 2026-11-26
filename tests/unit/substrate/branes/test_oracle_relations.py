"""Oracle relation fragment controls using real local transaction rollback.

Only driver syntax/output conversion is adapted to SQLite here. Native Oracle
trigger, cursor and transaction behavior needs the separate substrate control.
"""

import importlib.util
import sqlite3
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.kernel.domain.substrate.branes import BraneValidationError, RelationParticipant
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class _Transactions:
    def __init__(self, connection):
        self.connection = connection

    def require_writable(self, connection):
        if connection is not self.connection or not connection.in_transaction:
            raise TransactionScopeError("The original writer is unavailable.")

    @contextmanager
    def savepoint(self):
        self.connection.execute("SAVEPOINT relation_fragment").close()
        try:
            yield
        except BaseException:
            self.connection.execute("ROLLBACK TO relation_fragment").close()
            self.connection.execute("RELEASE relation_fragment").close()
            raise
        else:
            self.connection.execute("RELEASE relation_fragment").close()


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleRelationFragmentTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.database import statements
        from branespace.data_layer.oracle.substrate import relations

        self.statements, self.relations = statements, relations
        self.connection = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(self.connection.close)
        self.connection.execute("PRAGMA foreign_keys=ON").close()
        self.connection.executescript("""
            CREATE TABLE dual (value INTEGER);
            INSERT INTO dual VALUES (1);
            CREATE TABLE targets (id TEXT PRIMARY KEY);
            CREATE TABLE outer_work (id TEXT PRIMARY KEY);
            CREATE TABLE relations (
                id TEXT PRIMARY KEY, relation_type TEXT, source_event_id TEXT,
                weight REAL, schema_version INTEGER,
                created_at TEXT DEFAULT '2026-11-08T20:00:00Z'
            );
            CREATE TABLE relation_participants (
                relation_id TEXT REFERENCES relations(id), position INTEGER,
                role TEXT, target_type TEXT, target_id TEXT REFERENCES targets(id),
                PRIMARY KEY (relation_id, position)
            );
        """)
        self.connection.execute("BEGIN").close()
        self.connection.execute("INSERT INTO outer_work VALUES ('keep')").close()
        self.writer = self.relations.OracleRelationStore(
            self.connection,
            _Transactions(self.connection),
        )
        self.submissions = []
        self.enterContext(patch.object(self.relations, "execute_returning", self._returning))
        self.enterContext(patch.object(self.statements, "execute", self._execute))

    def _returning(self, connection, sql, parameters, *, outputs):
        self.assertIs(connection, self.connection)
        self.assertEqual(outputs, (("returned_created_at", str),))
        self.submissions.append("relation")
        sql = sql.replace("RETURNING created_at INTO :returned_created_at", "RETURNING created_at")
        cursor = connection.execute(sql, parameters)
        try:
            return {"returned_created_at": cursor.fetchone()[0]}
        finally:
            cursor.close()

    def _execute(self, connection, sql, parameters):
        self.assertIs(connection, self.connection)
        self.submissions.append("participants")
        cursor = connection.execute(sql, parameters)
        try:
            return cursor.rowcount
        finally:
            cursor.close()

    def participants(self, count, *, missing_last=False):
        values = tuple(
            RelationParticipant("rôle", "brane", str(index), index + 1) for index in range(count)
        )
        self.connection.executemany(
            "INSERT INTO targets VALUES (?)",
            ((item.target_id,) for item in values if not missing_last or item is not values[-1]),
        ).close()
        return values

    def create(self, participants, identity="relation"):
        return self.writer.create_relation(
            relation_id=identity,
            relation_type="fixture.related",
            source_event_id="event",
            participants=participants,
            weight=0.25,
            schema_version=2,
        )

    def assert_fragment_empty(self):
        for table in ("relations", "relation_participants"):
            self.assertEqual(
                self.connection.execute("SELECT COUNT(*) FROM " + table).fetchone(), (0,)
            )
        self.assertEqual(
            self.connection.execute("SELECT * FROM outer_work").fetchall(), [("keep",)]
        )

    def test_preserves_metadata_and_order_in_one_participant_submission(self):
        participants = self.participants(3)
        result = self.create(participants)
        self.assertEqual(result.participants, participants)
        self.assertEqual(
            (result.weight, result.schema_version, result.created_at),
            (0.25, 2, "2026-11-08T20:00:00Z"),
        )
        self.assertEqual(self.submissions, ["relation", "participants"])
        self.assertEqual(
            self.connection.execute(
                "SELECT position,role,target_id FROM relation_participants ORDER BY position",
            ).fetchall(),
            [(p.position, p.role, p.target_id) for p in participants],
        )

    def test_later_batch_failure_rolls_back_header_and_earlier_batch(self):
        participants = self.participants(101, missing_last=True)
        with self.assertRaises(sqlite3.IntegrityError):
            self.create(participants)
        self.assertEqual(self.submissions, ["relation", "participants", "participants"])
        self.assert_fragment_empty()
        self.create(participants[:2], "next")
        self.assertEqual(
            self.connection.execute("SELECT id FROM relations").fetchall(), [("next",)]
        )

    def test_incomplete_affected_count_rolls_back_written_fragment(self):
        participants = self.participants(3)
        execute = self._execute

        def short_count(connection, sql, parameters):
            return execute(connection, sql, parameters) - 1

        with (
            patch.object(self.statements, "execute", short_count),
            self.assertRaisesRegex(TransactionScopeError, "incomplete row set"),
        ):
            self.create(participants)
        self.assert_fragment_empty()

    def test_invalid_order_is_rejected_before_any_write(self):
        with self.assertRaises(BraneValidationError):
            self.create(tuple(reversed(self.participants(2))))
        self.assertEqual(self.submissions, [])
        self.assert_fragment_empty()
