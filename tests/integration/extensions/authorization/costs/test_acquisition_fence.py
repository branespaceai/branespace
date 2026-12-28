"""Adversarial coverage of the R&D observer, independent of the large fixture."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

from .acquisition_fence import AcquisitionFence, AcquisitionFenceViolation


class AcquisitionFenceTests(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.folder) / "sample.sqlite3"
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("CREATE TABLE sample(value INTEGER)")
            db.execute("INSERT INTO sample VALUES(1)")

    def run_fence(self, work, *, strict=True):
        self.meter = AcquisitionFence(strict=strict)
        with self.meter.enabled():
            owner = SQLiteConnectionOwner(self.path)
            provider = SimpleNamespace(path=self.path, connection_owner=owner)
            try:
                with self.meter.turn(provider):
                    work(self.meter, owner, provider)
            finally:
                owner.close()
        return self.meter.acquisition_report()

    def test_independent_mutation_actor_is_separate_and_measured(self):
        def work(meter, owner, _):
            with ThreadPoolExecutor(max_workers=1) as pool:

                def revoke():
                    with meter.actor("authority.revocation"), owner.connection() as db:
                        db.execute("BEGIN IMMEDIATE")
                        db.execute("UPDATE sample SET value=2")
                        db.execute("COMMIT")

                pool.submit(revoke).result(timeout=5)

        report = self.run_fence(work)
        self.assertEqual(report["counts"]["acquisitions"], 0)
        self.assertEqual(len(report["acquisitions"]), 1)
        self.assertEqual(report["acquisitions"][0]["actor"], "authority.revocation")
        self.assertFalse(report["violations"])

    def test_unmarked_child_thread_cannot_escape_the_turn(self):
        def work(_, owner, __):
            with ThreadPoolExecutor(max_workers=1) as pool:

                def read():
                    try:
                        with owner.connection(readonly=True):
                            self.fail("Unmarked child entered")
                    except Exception:
                        pass

                pool.submit(read).result(timeout=5)

        with self.assertRaises(AcquisitionFenceViolation):
            self.run_fence(work)
        self.assertIn("unbudgeted_acquisition", {r["code"] for r in self.meter.violations})
