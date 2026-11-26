"""A named operation must not hide additional native acquisitions."""

import sqlite3
import unittest
from contextlib import closing

from .native_calls import NativeCallMeter
from .sqlite_operations import operation_ledger


class SQLiteOperationLedgerTests(unittest.TestCase):
    def capture(self, work):
        meter = NativeCallMeter()
        with meter.enabled(), closing(sqlite3.connect(":memory:", isolation_level=None)) as db:
            db.execute("CREATE TABLE sample(value INTEGER)")
            db.execute("INSERT INTO sample VALUES(1)")
            with meter.measure("action.operation"), meter.phase("business.operation"):
                work(db, meter)
        return meter.direct_report()

    def test_independent_readback_is_counted_even_under_the_same_operation_name(self):
        def work(db, _):
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE sample SET value=2")
            db.execute("COMMIT")
            db.execute("BEGIN")
            db.execute("SELECT value FROM sample").fetchall()
            db.execute("ROLLBACK")

        result = operation_ledger(self.capture(work))
        self.assertEqual(result["counts"], {"transaction": 2})
        self.assertEqual([r["owner"] for r in result["acquisitions"]], ["business.operation"] * 2)
        self.assertFalse(result["unclosed"])

    def test_nested_session_cannot_hide_in_parent_transaction(self):
        def work(db, _):
            db.execute("BEGIN")
            with closing(sqlite3.connect(":memory:", isolation_level=None)) as other:
                other.execute("BEGIN")
                other.execute("SELECT 1").fetchall()
                other.execute("ROLLBACK")
            db.execute("ROLLBACK")

        result = operation_ledger(self.capture(work))
        self.assertEqual(result["counts"], {"transaction": 2})
        self.assertEqual(len({r["connection"] for r in result["acquisitions"]}), 2)

    def test_savepoints_and_protocol_do_not_disguise_autocommit_reads(self):
        def work(db, _):
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("SELECT value FROM sample").fetchall()
            db.execute("SELECT value FROM sample").fetchall()
            db.execute("BEGIN IMMEDIATE")
            db.execute("SAVEPOINT child")
            db.execute("UPDATE sample SET value=3")
            db.execute("RELEASE child")
            db.execute("COMMIT")

        raw = self.capture(work)
        result = operation_ledger(raw)
        self.assertEqual(result["counts"], {"autocommit_read": 2, "transaction": 1})
        assigned = result["protocol_calls"] + [
            c for r in result["acquisitions"] for c in r["calls"]
        ]
        expected = [c["id"] for c in raw["calls"] if c["method"] in {"execute", "executemany"}]
        self.assertCountEqual(assigned, expected)
        self.assertEqual(len(set(assigned)), len(assigned))

    def test_fixture_and_native_fetch_activity_are_excluded(self):
        def work(db, meter):
            with meter.fixture("setup"):
                db.execute("BEGIN")
                db.execute("UPDATE sample SET value=4")
                db.execute("COMMIT")
            db.execute("SELECT value FROM sample").fetchone()

        result = operation_ledger(self.capture(work))
        self.assertEqual(result["counts"], {"autocommit_read": 1})
        self.assertEqual(len(result["acquisitions"][0]["calls"]), 1)
