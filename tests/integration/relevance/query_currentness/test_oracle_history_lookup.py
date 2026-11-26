"""Indexed query history remains a candidate locator, including malformed facts."""

import json
import unittest
from uuid import uuid4

from branespace.data_layer.oracle.database.event_queries import (
    QUERY_OPERATION_LOOKUP,
    identity_match,
    query_operation_match,
)
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED, OracleFixture


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleQueryHistoryLookupTests(OracleFixture, unittest.TestCase):
    initialize_storage = False

    @classmethod
    def setUpClass(cls):
        import oracledb

        from branespace.data_layer.oracle.database import migrations

        super().setUpClass()
        with (
            oracledb.connect(
                user=cls.owner.user, password=cls.owner.password(), **cls.native
            ) as db,
            db.cursor() as cursor,
        ):
            cursor.execute(
                "CREATE TABLE events (sequence NUMBER PRIMARY KEY, "
                "event_type VARCHAR2(128), source VARCHAR2(128), payload_json CLOB CHECK "
                "(payload_json IS JSON))"
            )
            cls.migration = next(
                item
                for item in migrations.load_migrations()
                if item.name.endswith("query_operation_lookup")
            )
            cursor.execute(cls.migration.source)

    def setUp(self):
        import oracledb

        self.db = self.enterContext(
            oracledb.connect(user=self.owner.user, password=self.owner.password(), **self.native)
        )
        self.cursor = self.enterContext(self.db.cursor())
        self.cursor.execute("DELETE FROM events")

    def insert(self, payloads):
        from branespace.kernel.domain.relevance.query_history import (
            QUERY_OPERATION_EVENT,
            QUERY_OPERATION_SOURCE,
        )

        self.cursor.executemany(
            "INSERT INTO events VALUES (:1,:2,:3,:4)",
            [
                (index, kind, source, payload)
                for index, (kind, source, payload) in enumerate(
                    (
                        (kind, source, payload)
                        for payload in payloads
                        for kind, source in (
                            (QUERY_OPERATION_EVENT, QUERY_OPERATION_SOURCE),
                            (QUERY_OPERATION_EVENT, "invalid.source"),
                            ("invalid.event", QUERY_OPERATION_SOURCE),
                            ("unrelated.event", "unrelated.source"),
                        )
                    ),
                    1,
                )
            ],
        )
        self.db.commit()

    def test_index_preserves_exact_typed_selection_and_malformed_candidates(self):
        target, other = str(uuid4()), str(uuid4())
        encoded = json.dumps(target)
        self.insert(
            [
                json.dumps({"operation_id": value})
                for value in (
                    target,
                    other,
                    None,
                    123,
                    True,
                    [target],
                    {"nested": target},
                    target + "suffix",
                    "",
                )
            ]
            + [
                "{}",
                '{"operation_id":' + encoded + ',"operation_id":' + json.dumps(other) + "}",
                '{"operation_id":' + json.dumps(other) + ',"operation_id":' + encoded + "}",
                '{"operation_id":' + encoded + ',"nested":{"x":1,"x":2}}',
            ]
        )
        from branespace.kernel.domain.relevance.query_history import (
            QUERY_OPERATION_EVENT,
            QUERY_OPERATION_SOURCE,
        )

        base = "SELECT sequence FROM events WHERE (event_type=:kind OR source=:source) AND "
        args = dict(kind=QUERY_OPERATION_EVENT, source=QUERY_OPERATION_SOURCE, identity=target)
        self.cursor.execute(
            base + identity_match("operation_id", "identity") + " ORDER BY sequence", args
        )
        original = self.cursor.fetchall()
        self.cursor.execute(base + query_operation_match("identity") + " ORDER BY sequence", args)
        self.assertEqual(self.cursor.fetchall(), original)
        self.assertGreaterEqual(len(original), 3)
        self.assertIn(
            " ".join(QUERY_OPERATION_LOOKUP.split()), " ".join(self.migration.source.split())
        )

    def test_selective_history_uses_the_index(self):
        import time

        target = str(uuid4())
        self.insert(
            [json.dumps({"operation_id": str(uuid4()), "record": "x" * 1024}) for _ in range(2000)]
            + [json.dumps({"operation_id": target})]
        )
        self.cursor.callproc("DBMS_STATS.GATHER_TABLE_STATS", [self.owner.user, "EVENTS"])
        sql = "SELECT sequence FROM events WHERE " + query_operation_match("identity")
        self.cursor.execute(
            "EXPLAIN PLAN SET STATEMENT_ID='query_history_lookup' FOR " + sql, dict(identity=target)
        )
        self.cursor.execute(
            "SELECT object_name FROM plan_table WHERE statement_id='query_history_lookup'"
        )
        self.assertIn(("EVENTS_RELEVANCE_QUERY_IDENTITY",), self.cursor.fetchall())
        samples = {}
        for name, predicate in (
            ("original", identity_match("operation_id", "identity")),
            ("indexed", query_operation_match("identity")),
        ):
            sql = (
                "SELECT sequence FROM events WHERE (event_type='kernel.relevance.query_operation.recorded' "
                "OR source='kernel.relevance.query') AND " + predicate
            )
            times = []
            for _ in range(5):
                start = time.perf_counter()
                self.cursor.execute(sql, dict(identity=target))
                self.assertEqual(len(self.cursor.fetchall()), 3)
                times.append(round((time.perf_counter() - start) * 1000, 3))
            samples[name] = times
        # Timings are diagnostic; correctness and index selection are the gates.
        print("query_history_lookup_ms=" + json.dumps(samples))
