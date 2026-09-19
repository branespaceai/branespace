"""0057 indexes complete correlated history without changing canonical rows."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.governance.authorizations.ceremony_read_memo import _FACTS_READ
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore

_INDEX_NAMES = (
    "events_job_identity_idx",
    "events_run_identity_idx",
    "events_authorization_identity_idx",
    "events_operation_authorization_identity_idx",
)


def _rows(connection):
    return tuple(tuple(row) for row in connection.execute("SELECT * FROM events ORDER BY sequence"))


def _schema(connection):
    return tuple(
        tuple(row)
        for row in connection.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
        )
    )


def _queries(connection):
    statements = []
    connection.set_trace_callback(statements.append)
    try:
        SQLiteEventStore(connection).list_events_for_job_or_run(
            job_id="selected", run_id="selected"
        )
    finally:
        connection.set_trace_callback(None)
    (query,) = statements
    return ((query, ()), (_FACTS_READ, ("selected", "selected")))


class EventIdentityMigrationTests(unittest.TestCase):
    def test_upgrade_is_atomic_preserves_rows_and_indexes_both_live_query_branches(self):
        migrations = tuple(item for item in load_migrations() if item.version <= "0057")
        self.assertEqual(migrations[-1].version, "0057")
        before = migrations[:-1]
        with (
            tempfile.TemporaryDirectory() as directory,
            closing(connect_database(Path(directory) / "upgrade.sqlite3")) as connection,
        ):
            run_migrations(connection, before)
            selected_payloads = (
                {"job_id": "selected"},
                {"run_id": "selected"},
                {"job_id": "selected", "run_id": "selected"},
                {"authorization_id": "selected"},
                {"operation_record": {"authorization_id": "selected"}},
                {
                    "authorization_id": "selected",
                    "operation_record": {"authorization_id": "selected"},
                },
            )
            payloads = (
                *selected_payloads,
                *(
                    {
                        "job_id": f"foreign-{i}",
                        "run_id": f"foreign-{i}",
                        "authorization_id": f"foreign-{i}",
                        "operation_record": {"authorization_id": f"foreign-{i}"},
                    }
                    for i in range(2048)
                ),
            )
            connection.executemany(
                "INSERT INTO events (id,event_type,source,payload_json) VALUES (?,'fixture','test',?)",
                ((f"fixture-{i}", json.dumps(payload)) for i, payload in enumerate(payloads)),
            )
            rows, schema, ledger = (
                _rows(connection),
                _schema(connection),
                applied_migrations(connection),
            )
            queries = _queries(connection)
            expected = tuple(
                tuple(tuple(row) for row in connection.execute(query, params))
                for query, params in queries
            )
            for query, params in queries:
                plan = connection.execute("EXPLAIN QUERY PLAN " + query, params).fetchall()
                self.assertTrue(any("SCAN events" in row[3] for row in plan))
            broken = replace(
                migrations[-1], sql=migrations[-1].sql + "\nSELECT * FROM missing_fixture;\n"
            )
            with self.assertRaises(MigrationError):
                run_migrations(connection, (*before, broken))
            self.assertEqual(_schema(connection), schema)
            self.assertEqual(applied_migrations(connection), ledger)
            self.assertEqual(_rows(connection), rows)
            self.assertFalse(connection.in_transaction)

            self.assertEqual(run_migrations(connection, migrations), 1)
            self.assertEqual(run_migrations(connection, migrations), 0)
            self.assertEqual(_rows(connection), rows)
            self.assertEqual(applied_migrations(connection)[:-1], ledger)
            self.assertEqual(
                tuple(row for row in _schema(connection) if row[1] not in _INDEX_NAMES), schema
            )
            # Include planner statistics: do not rely on a forced index or empty-fixture plan.
            connection.execute("ANALYZE events")
            for offset, (query, params) in enumerate(queries):
                actual = tuple(tuple(row) for row in connection.execute(query, params))
                self.assertEqual(actual, expected[offset])
                self.assertEqual(len(actual), 3)
                plan = tuple(
                    row[3] for row in connection.execute("EXPLAIN QUERY PLAN " + query, params)
                )
                self.assertTrue(any("MULTI-INDEX OR" in part for part in plan), plan)
                self.assertFalse(any("SCAN events" in part for part in plan), plan)
                for name in _INDEX_NAMES[offset * 2 : offset * 2 + 2]:
                    self.assertTrue(
                        any(f"SEARCH events USING INDEX {name}" in part for part in plan), plan
                    )
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_invalid_json_cannot_create_partial_indexes_or_advance_migration(self):
        migrations = tuple(item for item in load_migrations() if item.version <= "0057")
        self.assertEqual(migrations[-1].version, "0057")
        with (
            tempfile.TemporaryDirectory() as directory,
            closing(connect_database(Path(directory) / "malformed.sqlite3")) as connection,
        ):
            run_migrations(connection, migrations[:-1])
            connection.execute("PRAGMA ignore_check_constraints=ON")
            connection.execute(
                "INSERT INTO events (id,event_type,source,payload_json) VALUES ('broken','fixture','test','{')"
            )
            connection.execute("PRAGMA ignore_check_constraints=OFF")
            before, ledger = _schema(connection), applied_migrations(connection)
            with self.assertRaises(MigrationError):
                run_migrations(connection, migrations)
            self.assertFalse(connection.in_transaction)
            self.assertEqual(_schema(connection), before)
            self.assertEqual(applied_migrations(connection), ledger)


if __name__ == "__main__":
    unittest.main()
