"""Counter units, native identity, trace association and private-value exclusion."""

import json
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from tests.integration.relevance.performance.meter import InstrumentationError

from .analysis import analyze
from .native_calls import NativeCallMeter, primary_trace, sql_shape, statement_kind


class NativeCallMeterTests(unittest.TestCase):
    def test_fixture_native_connection_counts_are_separate_from_product(self):
        meter = NativeCallMeter()
        with meter.enabled(), meter.measure("action.test"):
            with closing(sqlite3.connect(":memory:")) as product:
                product.execute("SELECT 1").fetchone()
            with meter.fixture("assertion"), closing(sqlite3.connect(":memory:")) as fixture:
                fixture.execute("SELECT 2").fetchone()
        report = meter.direct_report()
        (excluded,) = report["fixture_exclusions"]
        (window,) = report["windows"]
        self.assertTrue(report["valid"])
        self.assertEqual(excluded["window"], "action.test")
        self.assertIsNone(excluded["parent"])
        self.assertEqual(excluded["lifecycle"]["opened"], 1)
        self.assertEqual(excluded["lifecycle"]["closed"], 1)
        self.assertEqual(window["connections_opened"] - excluded["lifecycle"]["opened"], 1)
        self.assertEqual(window["connections_closed"] - excluded["lifecycle"]["closed"], 1)
        self.assertEqual(report["lifecycle"]["live"], 0)

    def test_retained_native_handles_cursor_calls_and_fixture_exclusion(self):
        meter = NativeCallMeter()
        with meter.enabled(), closing(sqlite3.connect(":memory:")) as db:
            self.assertIs(type(db), sqlite3.Connection)
            db.executescript("CREATE TABLE a(id); INSERT INTO a VALUES(1)")
            with closing(db.cursor()) as cursor, meter.measure("action.test"):
                query = "SELECT a.id FROM a JOIN a b ON a.id=b.id WHERE a.id=?"
                db.execute(query, (1,)).fetchall()
                cursor.execute(query, (1,)).fetchall()
                db.execute(query, (2,)).fetchall()
                with meter.fixture("assertion"):
                    db.execute("SELECT 3").fetchall()
        result = meter.direct_report()
        calls = [call for call in result["calls"] if call["method"] == "execute"]
        self.assertTrue(result["valid"])
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[0]["traces"][0]["equality"], calls[1]["traces"][0]["equality"])
        self.assertNotEqual(calls[0]["traces"][0]["equality"], calls[2]["traces"][0]["equality"])
        totals = analyze(result)["totals"]
        self.assertEqual(totals["product"]["execute"], 3)
        self.assertEqual(totals["fixture"]["execute"], 1)
        self.assertEqual(totals["product"]["read_execute"], 3)

    def test_triggers_implicit_begin_batches_scripts_failed_and_nested_calls(self):
        meter = NativeCallMeter()
        with meter.enabled(), closing(sqlite3.connect(":memory:")) as db:
            db.executescript(
                "CREATE TABLE a(id); CREATE TABLE b(id); CREATE TRIGGER t AFTER INSERT ON a "
                "BEGIN INSERT INTO b VALUES(new.id); END;"
            )
            with meter.measure("action.test"):
                db.execute("INSERT INTO a VALUES(?)", (1,))
                db.executemany("INSERT INTO a VALUES(?)", [(2,), (3,)])
                db.executescript("SELECT 10; SELECT 11;")
                with self.assertRaises(sqlite3.OperationalError):
                    db.execute("SELECT missing_column FROM a")
                db.create_function("nested", 0, lambda: db.execute("SELECT 42").fetchone()[0])
                self.assertEqual(db.execute("SELECT nested()").fetchone()[0], 42)
        result = meter.direct_report()
        calls = [call for call in result["calls"] if call["method"] == "execute"]
        self.assertEqual(len(calls), 4)
        self.assertEqual(sum(call["method"] == "executemany" for call in result["calls"]), 1)
        self.assertEqual(sum(call["method"] == "executescript" for call in result["calls"]), 1)
        insert = calls[0]
        self.assertGreater(sum(trace["count"] for trace in insert["traces"]), 1)
        sid = primary_trace(insert, result["statements"])["statement"]
        self.assertEqual(result["statements"][sid]["kind"], "INSERT")
        self.assertEqual(
            sum(call["outcome"] == "raised" and not call["traces"] for call in calls), 1
        )
        self.assertFalse(result["unassociated_trace_events"])
        self.assertEqual(analyze(result)["totals"]["product"]["untraced_execution"], 1)

    def test_native_transaction_methods_are_separate_calls(self):
        meter = NativeCallMeter()
        with (
            meter.enabled(),
            closing(sqlite3.connect(":memory:", autocommit=False)) as db,
            meter.measure("action.test"),
        ):
            db.execute("SELECT 1").fetchone()
            db.commit()
            db.rollback()
            db.__exit__(None, None, None)
        totals = analyze(meter.direct_report())["totals"]["product"]
        self.assertEqual(totals["execute"], 1)
        self.assertEqual(totals["native_commit"], 1)
        self.assertEqual(totals["native_rollback"], 1)
        self.assertEqual(totals["native___exit__"], 1)

    def test_unassociated_trace_fails_closed(self):
        meter = NativeCallMeter()
        with self.assertRaises(InstrumentationError), meter.enabled(), meter.measure("action.test"):
            meter._record_statement("SELECT 'private-marker'")
        result = meter.direct_report()
        self.assertFalse(result["valid"])
        self.assertEqual(result["observer_errors"], {"unassociated_sql_trace": 1})
        self.assertNotIn("private-marker", json.dumps(result))
        with self.assertRaises(ValueError):
            analyze(result)

    def test_lost_native_return_fails_closed(self):
        meter = NativeCallMeter()
        original = meter._record_native

        def omit_return(frame, event, operation):
            if event == "c_return" and getattr(operation, "__name__", None) == "execute":
                return
            original(frame, event, operation)

        with (
            self.assertRaises(InstrumentationError),
            meter.enabled(),
            closing(sqlite3.connect(":memory:")) as db,
            meter.measure("action.test"),
            patch.object(meter, "_record_native", omit_return),
        ):
            db.execute("SELECT 1")
        self.assertFalse(meter.direct_report()["valid"])

    def test_shapes_and_equality_ids_do_not_publish_private_values(self):
        marker = "never-publish-this-private-marker"
        meter = NativeCallMeter()
        with (
            meter.enabled(),
            closing(sqlite3.connect(":memory:")) as db,
            meter.measure("action.test"),
        ):
            db.execute("SELECT ? -- private-comment", (marker,)).fetchone()
            db.execute(f'SELECT "{marker}"').fetchone()
        encoded = json.dumps(meter.direct_report())
        self.assertNotIn(marker, encoded)
        self.assertNotIn("private-comment", encoded)
        self.assertNotIn("hmac", encoded.lower())
        self.assertEqual(
            sql_shape("SELECT 'secret''text', x'ABCD', 42, 4.2e+9, \"column\" /* hidden */"),
            "SELECT ?, ?, ?, ?, <quoted>",
        )
        self.assertEqual(sql_shape("SAVEPOINT generated_123"), "SAVEPOINT <savepoint>")
        self.assertEqual(sql_shape("SELECT 1_234, 0xAB_CD, 1_2.3_4e+5_6"), "SELECT ?, ?, ?")

    def test_with_prefixed_mutations_are_not_reads(self):
        meter = NativeCallMeter()
        with meter.enabled(), closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE a(id)")
            with meter.measure("action.test"):
                db.execute("WITH value(x) AS (SELECT 1) INSERT INTO a SELECT x FROM value")
        self.assertEqual(analyze(meter.direct_report())["totals"]["product"]["read_execute"], 0)
        self.assertEqual(statement_kind("WITH v(x) AS (SELECT ?) SELECT x FROM v"), "SELECT")


if __name__ == "__main__":
    unittest.main()
