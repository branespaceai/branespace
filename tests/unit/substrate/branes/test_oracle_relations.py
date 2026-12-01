"""Oracle relation fragment controls using real local transaction rollback.

Only driver syntax/output conversion is adapted to SQLite here. Native Oracle
trigger, cursor and transaction behavior needs the separate substrate control.
"""

import importlib.util
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

from branespace.kernel.domain.substrate.branes import BraneValidationError, RelationParticipant
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class _OracleFixtureConnection(sqlite3.Connection):
    def cursor(self):
        return _OracleFixtureCursor(self)


class _OracleFixtureCursor(sqlite3.Cursor):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def var(self, value_type, *, size=None):
        return Mock(spec=["getvalue"])

    @property
    def description(self):
        return tuple(SimpleNamespace(name=column[0]) for column in super().description)

    def execute(self, statement, parameters, *, fetch_lobs=False):
        if statement.startswith("BEGIN "):
            self.connection.submissions.append("relation and participants")
            header, count_header, members, count_members, end = statement[6:].split("; ")
            assert (count_header, count_members, end) == (
                ":nh := SQL%ROWCOUNT",
                ":np := SQL%ROWCOUNT",
                "END;",
            )
            header = header.removesuffix(" INTO :created")
            super().execute(header, parameters)
            parameters["created"].getvalue.return_value = self.fetchone()[0]
            parameters["nh"].getvalue.return_value = self.rowcount
            super().execute(members, parameters)
            parameters["np"].getvalue.return_value = self.rowcount - self.connection.count_shortfall
            return self
        if statement.startswith("INSERT INTO relations "):
            self.connection.submissions.append("relation")
        elif statement.startswith("INSERT INTO relation_participants "):
            self.connection.submissions.append("participants")
        return super().execute(statement, parameters)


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
        from branespace.data_layer.oracle.substrate.relations import OracleRelationStore

        self.connection = sqlite3.connect(
            ":memory:", isolation_level=None, factory=_OracleFixtureConnection
        )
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
        self.writer = OracleRelationStore(
            self.connection,
            _Transactions(self.connection),
        )
        self.connection.submissions = self.submissions = []
        self.connection.count_shortfall = 0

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
        self.assertEqual(self.submissions, ["relation and participants"])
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
        self.connection.count_shortfall = 1
        with self.assertRaisesRegex(TransactionScopeError, "incomplete row set"):
            self.create(participants)
        self.assert_fragment_empty()

    def test_invalid_order_is_rejected_before_any_write(self):
        with self.assertRaises(BraneValidationError):
            self.create(tuple(reversed(self.participants(2))))
        self.assertEqual(self.submissions, [])
        self.assert_fragment_empty()
