"""Correlated event reads preserve the complete selected history and caller snapshot."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.substrate.events import store as event_store
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.secrets import SECRET_EVENT_SOURCE, SECRET_STORED_EVENT_TYPE
from tests.support.substrate.oracle import (
    ORACLE_AVAILABLE,
    ORACLE_REQUIRED,
    OracleFixture,
    oracledb,
)


def _event_database(directory):
    path = Path(directory) / "events.sqlite3"
    with closing(connect_database(path)) as connection:
        # This repository boundary needs only the canonical event schema.
        run_migrations(connection, load_migrations())
    return path


class CorrelatedEventHistoryTests(unittest.TestCase):
    def test_matches_full_ledger_filter_without_duplicates_or_type_actor_filter(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _event_database(directory)
            with closing(connect_database(path)) as connection:
                store = SQLiteEventStore(connection)
                rows = [
                    ({"job_id": "another"}, "foreign", None),
                    ({"job_id": "selected-job"}, "job.created", "initiator"),
                    ({"run_id": "selected-run"}, "unexpected.event", "foreign-actor"),
                    ({"job_id": "selected-job", "run_id": "selected-run"}, "both", None),
                    ({"run_id": "selected-run", "job_id": "another"}, "cross-job", "actor"),
                    ({"nested": {"job_id": "selected-job"}}, "nested", None),
                    ({"job_id": ["selected-job"], "run_id": None}, "wrong-types", None),
                ]
                for payload, kind, actor in rows:
                    store.append(event_type=kind, actor_id=actor, source="test", payload=payload)
                expected = tuple(
                    event
                    for event in store.list_events()
                    if event.payload.get("job_id") == "selected-job"
                    or event.payload.get("run_id") == "selected-run"
                )
                with patch.object(
                    event_store, "_decode_event_row", wraps=event_store._decode_event_row
                ) as decode:
                    selected = store.list_events_for_job_or_run(
                        job_id="selected-job", run_id="selected-run"
                    )
                self.assertEqual(selected, expected)
                self.assertEqual(decode.call_count, 4)
                self.assertEqual(
                    tuple(event.event_type for event in selected),
                    ("job.created", "unexpected.event", "both", "cross-job"),
                )
                self.assertEqual(
                    store.list_events_for_job_or_run(job_id="absent", run_id="absent"), ()
                )

    def test_text_identity_comparison_does_not_coerce_json_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _event_database(directory)
            with closing(connect_database(path)) as connection:
                store = SQLiteEventStore(connection)
                for value in (1, True, None, [1], {"key": 1}, "1", "[1]", '{"key":1}'):
                    store.append(
                        event_type="fixture",
                        actor_id=None,
                        source="test",
                        payload={"job_id": value, "run_id": value},
                    )
                for identity in ("1", "[1]", '{"key":1}'):
                    with self.subTest(identity=identity):
                        selected = store.list_events_for_job_or_run(
                            job_id=identity, run_id=identity
                        )
                        self.assertEqual(len(selected), 1)
                        self.assertEqual(selected[0].payload["job_id"], identity)
                for invalid in (None, 1, "", " padded "):
                    for key in ("job_id", "run_id"):
                        with (
                            self.subTest(key=key, invalid=invalid),
                            self.assertRaises(EventValidationError),
                        ):
                            store.list_events_for_job_or_run(
                                **{"job_id": "job", "run_id": "run", key: invalid}
                            )

    def test_selected_malformed_payloads_still_use_full_event_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _event_database(directory)
            with closing(connect_database(path)) as connection:
                store = SQLiteEventStore(connection)
                for payload, event_type, source in (
                    ('{"job_id":"selected","job_id":"other"}', "fixture", "test"),
                    ('{"run_id":"selected","other":1,"other":2}', "fixture", "test"),
                    ('{"job_id":"selected"}', SECRET_STORED_EVENT_TYPE, SECRET_EVENT_SOURCE),
                ):
                    with self.subTest(payload=payload):
                        connection.execute("SAVEPOINT malformed")
                        try:
                            connection.execute(
                                "INSERT INTO events (id,event_type,source,payload_json) VALUES (?,?,?,?)",
                                ("malformed", event_type, source, payload),
                            )
                            with self.assertRaises(EventValidationError):
                                store.list_events_for_job_or_run(
                                    job_id="selected", run_id="selected"
                                )
                        finally:
                            connection.execute("ROLLBACK TO malformed")
                            connection.execute("RELEASE malformed")

    def test_unrelated_invalid_domain_record_does_not_block_selected_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _event_database(directory)
            with closing(connect_database(path)) as connection:
                store = SQLiteEventStore(connection)
                expected = store.append(
                    event_type="fixture",
                    actor_id=None,
                    source="test",
                    payload={"job_id": "selected"},
                )
                connection.execute(
                    "INSERT INTO events (id,event_type,source,payload_json) VALUES (?,?,?,?)",
                    (
                        "unrelated-invalid",
                        SECRET_STORED_EVENT_TYPE,
                        SECRET_EVENT_SOURCE,
                        '{"job_id":"unrelated"}',
                    ),
                )
                with self.assertRaises(EventValidationError):
                    store.list_events()
                self.assertEqual(
                    store.list_events_for_job_or_run(job_id="selected", run_id="run"), (expected,)
                )
                connection.execute(
                    "INSERT INTO events (id,event_type,source,payload_json) VALUES (?,?,?,?)",
                    ("ambiguous", "fixture", "test", '{"job_id":"unrelated","job_id":"selected"}'),
                )
                # Indexed correlation is not a global corruption audit. This row is
                # not a valid Event: exact materialization must still reject it.
                self.assertEqual(
                    store.list_events_for_job_or_run(job_id="selected", run_id="run"),
                    (expected,),
                )
                with self.assertRaises(EventValidationError):
                    store.get_event("ambiguous")

    def test_read_joins_snapshot_and_observes_append_after_snapshot_ends(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _event_database(directory)
            with (
                closing(connect_database(path)) as connection,
                closing(connect_database(path)) as other,
            ):
                # Disposable WAL fixture permits an actual commit during the read snapshot.
                connection.execute("PRAGMA journal_mode=WAL")
                store = SQLiteEventStore(connection)
                first = store.append(
                    event_type="first", actor_id=None, source="test", payload={"job_id": "job"}
                )
                with sqlite_read_snapshot(connection):
                    self.assertEqual(
                        store.list_events_for_job_or_run(job_id="job", run_id="run"), (first,)
                    )
                    second = SQLiteEventStore(other).append(
                        event_type="later", actor_id=None, source="test", payload={"run_id": "run"}
                    )
                    self.assertEqual(
                        store.list_events_for_job_or_run(job_id="job", run_id="run"), (first,)
                    )
                    self.assertTrue(connection.in_transaction)
                self.assertFalse(connection.in_transaction)
                self.assertEqual(
                    store.list_events_for_job_or_run(job_id="job", run_id="run"), (first, second)
                )
                connection.execute("SAVEPOINT rolled_back")
                store.append(
                    event_type="discarded", actor_id=None, source="test", payload={"job_id": "job"}
                )
                self.assertEqual(
                    len(store.list_events_for_job_or_run(job_id="job", run_id="run")), 3
                )
                connection.execute("ROLLBACK TO rolled_back")
                connection.execute("RELEASE rolled_back")
                self.assertEqual(
                    store.list_events_for_job_or_run(job_id="job", run_id="run"), (first, second)
                )


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleExecutionLookupTests(OracleFixture, unittest.TestCase):
    initialize_storage = False

    @classmethod
    def setUpClass(cls):
        from branespace.data_layer.oracle.database.migrations import load_migrations

        super().setUpClass()
        with (
            oracledb.connect(
                user=cls.owner.user, password=cls.owner.password(), **cls.native
            ) as db,
            db.cursor() as cursor,
        ):
            cursor.execute(
                "CREATE TABLE events (sequence NUMBER PRIMARY KEY, "
                "event_type VARCHAR2(128), payload_json CLOB CHECK (payload_json IS JSON))"
            )
            cls.migrations = tuple(
                item for item in load_migrations() if item.name.endswith("run_event_lookup")
            )
            for migration in cls.migrations:
                cursor.execute(migration.source)

    def setUp(self):
        self.db = self.enterContext(
            oracledb.connect(user=self.owner.user, password=self.owner.password(), **self.native)
        )
        self.cursor = self.enterContext(self.db.cursor())
        self.cursor.execute("DELETE FROM events")

    def insert(self, payloads):
        self.cursor.executemany(
            "INSERT INTO events VALUES (:1,'test.event',:2)",
            [(index, payload) for index, payload in enumerate(payloads, 1)],
        )
        self.db.commit()

    def test_execution_candidates_preserve_duplicates_types_lengths_and_order(self):
        from branespace.data_layer.oracle.database.event_queries import (
            EXECUTION_LOOKUPS,
            identity_match,
        )
        from branespace.data_layer.oracle.substrate.events import _correlation

        target, other = str(uuid4()), str(uuid4())
        values = (
            target,
            target,
            other,
            None,
            123,
            True,
            [target],
            {"nested": target},
            target + "suffix",
            "",
            "?",
            "x" * 600,
            "é" * 300,
            "é" + target,
        )
        payloads = ["{}", json.dumps({"job_id": target, "run_id": target})]
        for field in EXECUTION_LOOKUPS:
            payloads.extend(json.dumps({field: value}) for value in values)
            payloads.extend(
                (
                    '{"'
                    + field
                    + '":'
                    + json.dumps(target)
                    + ',"'
                    + field
                    + '":'
                    + json.dumps(other)
                    + "}",
                    '{"'
                    + field
                    + '":'
                    + json.dumps(other)
                    + ',"'
                    + field
                    + '":'
                    + json.dumps(target)
                    + "}",
                    json.dumps({field: target})[:-1] + ',"nested":{"x":1,"x":2}}',
                )
            )
        self.insert(payloads)
        for value in (target, other, "?", "x" * 600, "é" * 300, "é" + target):
            for fields in (("job_id",), ("run_id",), ("job_id", "run_id")):
                with self.subTest(fields=fields, value_length=len(value)):
                    args = dict.fromkeys(fields, value)
                    original = " OR ".join(
                        "(" + identity_match(field, field) + ")" for field in fields
                    )
                    indexed = " OR ".join(
                        "(" + _correlation(field, value) + ")" for field in fields
                    )
                    base = "SELECT sequence FROM events WHERE "
                    for tail in (
                        " ORDER BY sequence",
                        " ORDER BY sequence FETCH FIRST 1 ROWS ONLY",
                    ):
                        self.cursor.execute(base + original + tail, args)
                        expected = self.cursor.fetchall()
                        self.cursor.execute(base + indexed + tail, args)
                        self.assertEqual(self.cursor.fetchall(), expected)
                        self.assertTrue(expected)
        for expression in EXECUTION_LOOKUPS.values():
            self.assertTrue(
                any(
                    " ".join(expression.split()) in " ".join(item.source.split())
                    for item in self.migrations
                )
            )

    def test_model_steering_run_lookup_keeps_conflicting_and_malformed_turn_evidence(self):
        from branespace.data_layer.common.agent_custody.turns.run_binding import (
            input_run_turn_query,
        )
        from branespace.data_layer.oracle.database.event_queries import execution_identity_match

        run, projected, historical, ambiguous, foreign = (str(uuid4()) for _ in range(5))
        turn_event = "kernel.conversation.turn.agent_run_bound"
        payload = json.dumps({"run_id": run, "turn_id": ambiguous})
        events = [
            (turn_event, json.dumps({"run_id": run, "turn_id": historical})),
            (turn_event, payload[:-1] + ',"nested":{"k":1,"k":2}}'),
            (turn_event, json.dumps({"run_id": run, "turn_id": "invalid"})),
            (turn_event, json.dumps({"run_id": [run], "turn_id": foreign})),
            ("unrelated.event", json.dumps({"run_id": run, "turn_id": foreign})),
        ]
        self.cursor.executemany(
            "INSERT INTO events VALUES (:1,:2,:3)",
            [(index, kind, value) for index, (kind, value) in enumerate(events, 1)],
        )
        query = input_run_turn_query("oracle")
        self.assertIn(execution_identity_match("run_id", "input_run"), query)
        self.cursor.execute(
            "WITH conversation_agent_turns AS (SELECT :projected AS turn_id, :input_run AS run_id FROM dual) "
            + query,
            dict(
                input_run=run, projected=projected, input_turn_pattern="kernel.conversation.turn.%"
            ),
        )
        self.assertEqual({row[0] for row in self.cursor}, {projected, historical, ambiguous, None})

    def test_job_or_run_query_uses_sparse_indexes(self):
        from time import perf_counter

        from branespace.data_layer.oracle.database.event_queries import identity_match
        from branespace.data_layer.oracle.substrate.events import _correlation

        target = str(uuid4())
        self.insert(
            [
                json.dumps({field: str(uuid4()), "record": "x" * 1024})
                for field in ("job_id", "run_id", "unrelated")
                for _ in range(2000)
            ]
            + [
                json.dumps({"job_id": target, "run_id": target}),
                json.dumps({"run_id": target}),
                json.dumps({"job_id": target}),
            ]
        )
        self.cursor.callproc("DBMS_STATS.GATHER_TABLE_STATS", [self.owner.user, "EVENTS"])
        args = dict(job_id=target, run_id=target)
        queries = {
            name: "SELECT sequence FROM events WHERE ("
            + match("job_id")
            + ") OR ("
            + match("run_id")
            + ") ORDER BY sequence"
            for name, match in (
                ("original", lambda field: identity_match(field, field)),
                ("indexed", lambda field: _correlation(field, target)),
            )
        }
        self.cursor.execute(
            "EXPLAIN PLAN SET STATEMENT_ID='execution_lookup' FOR " + queries["indexed"], args
        )
        self.cursor.execute(
            "SELECT object_name FROM plan_table WHERE statement_id='execution_lookup'"
        )
        plan = self.cursor.fetchall()
        self.assertIn(("EVENTS_JOB_IDENTITY",), plan)
        self.assertIn(("EVENTS_RUN_IDENTITY",), plan)
        samples = {name: [] for name in queries}
        for cycle in range(5):
            for name in tuple(queries) if cycle % 2 == 0 else tuple(reversed(queries)):
                started = perf_counter()
                self.cursor.execute(queries[name], args)
                self.assertEqual(self.cursor.fetchall(), [(6001,), (6002,), (6003,)])
                samples[name].append(round((perf_counter() - started) * 1000, 3))
        print("execution_lookup_ms=" + json.dumps(samples))
