"""Guard repeated-read accounting against native and SQL transaction boundaries."""

import copy
import hashlib
import sqlite3
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .analysis import analyze
from .native_calls import NativeCallMeter
from .scenario import _verify_manifest, _wrap


class NativeCallAnalysisTests(unittest.TestCase):
    def capture(self, action, *, autocommit=False):
        meter = NativeCallMeter()
        with meter.enabled(), closing(sqlite3.connect(":memory:", autocommit=autocommit)) as db:
            db.execute("CREATE TABLE a(id)")
            db.execute("INSERT INTO a VALUES(1)")
            db.commit()
            with meter.measure("action.test"), meter.phase("request.execute"):
                action(db, meter)
        return meter.direct_report()

    def test_native_commit_rollback_and_context_exit_break_duplicate_intervals(self):
        def action(db, _meter):
            db.execute("SELECT id FROM a").fetchone()
            db.execute("SELECT id FROM a").fetchone()
            db.commit()
            db.execute("SELECT id FROM a").fetchone()
            db.rollback()
            db.execute("SELECT id FROM a").fetchone()
            db.__exit__(None, None, None)
            db.execute("SELECT id FROM a").fetchone()

        result = analyze(self.capture(action))
        self.assertEqual(result["totals"]["product"]["read_execute"], 5)
        self.assertEqual(len(result["same_snapshot_repeats"]), 1)

    def test_every_nonread_execution_is_a_barrier(self):
        def action(db, _meter):
            for statement in (
                "PRAGMA busy_timeout=1000",
                "SAVEPOINT fence",
                "RELEASE fence",
                "WITH value(x) AS (SELECT 2) UPDATE a SET id=(SELECT x FROM value)",
            ):
                if statement == "RELEASE fence":
                    db.execute("SAVEPOINT fence")
                db.execute("SELECT id FROM a").fetchone()
                db.execute(statement)
                db.execute("SELECT id FROM a").fetchone()
                db.commit()

        self.assertFalse(analyze(self.capture(action))["same_snapshot_repeats"])

    def test_fixture_reads_do_not_prime_product_repeated_read_accounting(self):
        def action(db, meter):
            with meter.fixture("assertion"):
                db.execute("SELECT id FROM a").fetchone()
            db.execute("SELECT id FROM a").fetchone()

        result = analyze(self.capture(action))
        self.assertEqual(result["totals"]["fixture"]["execute"], 1)
        self.assertEqual(result["totals"]["product"]["execute"], 1)
        self.assertFalse(result["same_snapshot_repeats"])

    def test_parent_child_phase_counts_are_exclusive(self):
        def action(db, meter):
            with meter.phase("direct.reserve"), meter.phase("direct.require_current"):
                db.execute("SELECT id FROM a").fetchone()

        result = analyze(self.capture(action))
        self.assertEqual(list(result["phases"]), ["06 resource reservation"])
        self.assertEqual(result["phases"]["06 resource reservation"]["execute"], 1)

    def test_unmatched_or_incomplete_evidence_is_rejected(self):
        raw = self.capture(lambda db, _meter: db.execute("SELECT id FROM a").fetchone())
        for defect in ("trace", "open", "unassociated", "order"):
            with self.subTest(defect=defect):
                bad = copy.deepcopy(raw)
                if defect == "trace":
                    bad["calls"][0]["traces"][0]["count"] += 1
                elif defect == "open":
                    bad["calls"][0]["outcome"] = "open"
                elif defect == "unassociated":
                    bad["unassociated_trace_events"] = {"S001": 1}
                else:
                    bad["calls"][0]["id"] += 1
                with self.assertRaises(ValueError):
                    analyze(bad)

    def test_changed_frozen_source_is_rejected_before_measurement(self):
        import json

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.py"
            source.write_text("original")
            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps({"source.py": hashlib.sha256(source.read_bytes()).hexdigest()})
            )
            self.assertEqual(
                _verify_manifest(root, manifest), hashlib.sha256(manifest.read_bytes()).hexdigest()
            )
            source.write_text("changed")
            with self.assertRaises(ValueError):
                _verify_manifest(root, manifest)

    def test_removed_optional_hook_is_explicit_and_required_hook_fails(self):
        omitted = []
        with ExitStack() as resources:
            _wrap(resources, NativeCallMeter(), object(), "removed", "direct.removed", omitted)
            self.assertEqual(omitted, ["direct.removed"])
            with self.assertRaises(RuntimeError):
                _wrap(
                    resources,
                    NativeCallMeter(),
                    object(),
                    "entry",
                    "request.entry",
                    omitted,
                    required=True,
                )


if __name__ == "__main__":
    unittest.main()
