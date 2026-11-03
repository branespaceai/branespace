"""Portable entry-counter units and value-free output, using real driver methods."""

import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from .portable_driver_calls import PortableDriverCalls


class PortableDriverCallTests(unittest.TestCase):
    def meter(self):
        return PortableDriverCalls(root=Path(__file__).resolve().parents[5])

    def test_actual_sqlite_methods_failures_fixtures_and_private_values(self):
        meter = self.meter()
        marker = "must-never-enter-an-observation"
        with meter.enabled(), closing(sqlite3.connect(":memory:")) as connection:
            self.assertIs(type(connection), sqlite3.Connection)
            connection.execute("CREATE TABLE example(value)")
            with meter.measure("action.read"), meter.phase("authority"):
                connection.execute("SELECT ?", (marker,)).fetchone()
                with closing(connection.cursor()) as cursor:
                    cursor.executemany("INSERT INTO example VALUES (?)", [(marker,), (marker,)])
                    cursor.execute("SELECT value FROM example").fetchall()
                with self.assertRaises(sqlite3.OperationalError):
                    connection.execute("SELECT missing FROM example")
                connection.commit()
                connection.rollback()
                with meter.fixture("assertion"):
                    connection.execute("SELECT 1").fetchone()
        report = meter.report()
        self.assertTrue(report["valid"])
        product = report["windows"]["action.read"]["product"]
        self.assertEqual(product["execute"], 3)
        self.assertEqual(product["executemany"], 1)
        self.assertEqual(product["commit"], 1)
        self.assertEqual(product["rollback"], 1)
        self.assertEqual(report["windows"]["action.read"]["fixture"]["execute"], 1)
        self.assertTrue(any(row["outcome"] == "raised" for row in report["calls"]))
        self.assertNotIn(marker, json.dumps(report))
        self.assertNotIn("SELECT", json.dumps(report))

    def test_real_pymysql_batch_delegation_is_separate_from_application_entries(self):
        try:
            import pymysql
        except ImportError:
            self.skipTest("PyMySQL is not installed")

        connection = pymysql.Connection(defer_connect=True)
        cursor = connection.cursor()
        meter = self.meter()
        # Only the wire is substituted: actual driver execute/executemany code
        # runs. These assertions test observer units, not native conformance.
        with (
            patch.object(cursor, "_query", return_value=1),
            meter.enabled(),
            meter.measure("action.batch"),
        ):
            cursor.execute("SELECT 1")
            cursor.executemany("SELECT %s", [(1,), (2,)])
        report = meter.report()
        self.assertTrue(report["valid"])
        totals = report["windows"]["action.batch"]
        self.assertEqual(totals["product"]["execute"], 1)
        self.assertEqual(totals["product"]["executemany"], 1)
        self.assertEqual(totals["driver_internal"]["execute"], 2)

    def test_application_callback_nested_execute_is_a_second_external_entry(self):
        meter = self.meter()
        with meter.enabled(), closing(sqlite3.connect(":memory:")) as connection:
            connection.create_function(
                "nested", 0, lambda: connection.execute("SELECT 1").fetchone()[0]
            )
            with meter.measure("action.callback"):
                connection.execute("SELECT nested()").fetchone()
        report = meter.report()
        self.assertEqual(report["windows"]["action.callback"]["product"]["execute"], 2)
        executions = [row for row in report["calls"] if row["method"] == "execute"]
        self.assertEqual(executions[1]["parent"], executions[0]["id"])

    def test_oracle_decorated_driver_entry_is_counted_even_when_it_fails_before_io(self):
        try:
            import oracledb
        except ImportError:
            self.skipTest("python-oracledb is not installed")

        cursor = object.__new__(oracledb.Cursor)
        meter = self.meter()
        with (
            meter.enabled(),
            meter.measure("action.oracle"),
            self.assertRaises(oracledb.InterfaceError),
        ):
            cursor.execute("private-statement-must-not-be-retained")
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"]["action.oracle"]["product"]["execute"], 1)
        self.assertNotIn("private-statement", json.dumps(report))
