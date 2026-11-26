"""Adversarial coverage of the R&D observer, independent of the large fixture."""

import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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

    def test_default_off_hook_changes_no_product_behavior(self):
        owner = SQLiteConnectionOwner(self.path)
        try:
            with (
                patch.dict(os.environ, {"BRANESPACE_RND_SQLITE_ACQUISITIONS": "0"}),
                patch("branespace.data_layer.sqlite.transactions.resources.sys.audit") as audit,
                owner.connection(readonly=True) as db,
            ):
                self.assertEqual(db.execute("SELECT value FROM sample").fetchone()[0], 1)
            audit.assert_not_called()
        finally:
            owner.close()

    def test_one_owned_snapshot_has_complete_attribution(self):
        def work(meter, owner, provider):
            with (
                meter.operation(
                    "worker.admission", owner=self, provider=provider, budget_row="worker.admission"
                ),
                owner.connection(readonly=True) as db,
            ):
                db.execute("BEGIN")
                self.assertEqual(db.execute("SELECT value FROM sample").fetchone()[0], 1)
                db.execute("ROLLBACK")

        report = self.run_fence(work)
        self.assertEqual(report["violations"], [])
        self.assertEqual(report["counts"]["acquisitions"], 1)
        self.assertEqual(report["counts"]["cuts"], 1)
        self.assertEqual(report["observer_errors"], {})
        self.assertEqual(report["acquisitions"][0]["operation"], 1)

    def test_python_return_values_are_not_inspected_as_native_calls(self):
        class OpaqueResult:
            def __getattribute__(self, name):
                if name == "__self__":
                    raise AssertionError("Observer inspected a Python return value")
                return super().__getattribute__(name)

        result = OpaqueResult()

        def work(meter, owner, provider):
            def returned():
                return result

            self.assertIs(returned(), result)
            with (
                meter.operation(
                    "worker.admission", owner=self, provider=provider, budget_row="worker.admission"
                ),
                owner.connection(readonly=True) as db,
            ):
                db.execute("BEGIN")
                self.assertEqual(db.execute("SELECT value FROM sample").fetchone()[0], 1)
                db.execute("ROLLBACK")

        report = self.run_fence(work)
        self.assertEqual(report["observer_errors"], {})
        self.assertEqual(report["counts"]["cuts"], 1)
        self.assertEqual(report["counts"]["acquisitions"], 1)

    def test_a_phase_name_alone_cannot_authorize_a_borrow(self):
        def work(meter, owner, _):
            with meter.phase("worker.admission"), owner.connection(readonly=True):
                self.fail("Unowned borrower entered")

        with self.assertRaises(AcquisitionFenceViolation):
            self.run_fence(work)
        self.assertEqual(self.meter.violations[0]["code"], "unbudgeted_acquisition")

    def test_swallowed_violation_still_fails_the_turn(self):
        def work(_, owner, __):
            try:
                with owner.connection(readonly=True):
                    self.fail("Unowned borrower entered")
            except Exception:
                pass

        with self.assertRaises(AcquisitionFenceViolation):
            self.run_fence(work)
        self.assertTrue(self.meter.violations)

    def test_second_borrow_cannot_share_the_first_permit(self):
        def work(meter, owner, provider):
            with meter.operation(
                "worker.admission", owner=self, provider=provider, budget_row="worker.admission"
            ):
                for _ in range(2):
                    with owner.connection(readonly=True) as db:
                        db.execute("SELECT value FROM sample").fetchall()

        with self.assertRaises(AcquisitionFenceViolation):
            self.run_fence(work)
        self.assertIn("extra_acquisition", {r["code"] for r in self.meter.violations})

    def test_second_snapshot_on_one_connection_is_not_hidden(self):
        def work(meter, owner, provider):
            with (
                meter.operation(
                    "worker.admission", owner=self, provider=provider, budget_row="worker.admission"
                ),
                owner.connection(readonly=True) as db,
            ):
                db.execute("BEGIN")
                db.execute("SELECT value FROM sample").fetchall()
                db.execute("ROLLBACK")
                db.execute("BEGIN")
                self.fail("Second snapshot started")

        with self.assertRaises(AcquisitionFenceViolation):
            self.run_fence(work)
        self.assertIn("extra_snapshot", {r["code"] for r in self.meter.violations})

    def test_repeating_a_budget_row_cannot_mint_a_second_operation(self):
        def work(meter, owner, provider):
            for _ in range(2):
                with (
                    meter.operation(
                        "worker.admission",
                        owner=self,
                        provider=provider,
                        budget_row="worker.admission",
                    ),
                    owner.connection(readonly=True),
                ):
                    pass

        with self.assertRaises(AcquisitionFenceViolation):
            self.run_fence(work)
        self.assertIn("repeated_budget_row", {r["code"] for r in self.meter.violations})

    def test_unknown_budget_row_cannot_authorize_an_acquisition(self):
        def work(meter, owner, provider):
            with (
                meter.operation("extra", owner=self, provider=provider, budget_row="extra"),
                owner.connection(readonly=True),
            ):
                self.fail("Unknown budget row entered")

        with self.assertRaises(AcquisitionFenceViolation):
            self.run_fence(work)
        self.assertEqual(self.meter.acquisition_report()["counts"]["unbudgeted"], 1)

    def test_savepoints_cannot_hide_a_second_snapshot(self):
        def work(meter, owner, provider):
            with (
                meter.operation(
                    "worker.admission", owner=self, provider=provider, budget_row="worker.admission"
                ),
                owner.connection(readonly=True) as db,
            ):
                db.execute("SAVEPOINT first")
                db.execute("SELECT value FROM sample").fetchall()
                db.execute("RELEASE first")
                db.execute("SAVEPOINT second")
                self.fail("Second snapshot started")

        with self.assertRaises(AcquisitionFenceViolation):
            self.run_fence(work)
        self.assertIn("extra_snapshot", {r["code"] for r in self.meter.violations})

    def test_native_handle_bypass_is_blocked_before_mutation(self):
        def work(_, __, ___):
            with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
                db.execute("UPDATE sample SET value=9")

        with self.assertRaises(AcquisitionFenceViolation):
            self.run_fence(work)
        self.assertIn("unmanaged_acquisition", {r["code"] for r in self.meter.violations})
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT value FROM sample").fetchone()[0], 1)

    def test_different_provider_cannot_borrow_an_operation_name(self):
        def work(meter, _, provider):
            other = SQLiteConnectionOwner(self.path)
            try:
                with (
                    meter.operation(
                        "worker.admission",
                        owner=self,
                        provider=provider,
                        budget_row="worker.admission",
                    ),
                    other.connection(readonly=True),
                ):
                    self.fail("Foreign provider entered")
            finally:
                other.close()

        with self.assertRaises(AcquisitionFenceViolation):
            self.run_fence(work)
        self.assertIn("foreign_acquisition_owner", {r["code"] for r in self.meter.violations})

    def test_a_raw_handle_cannot_hide_inside_an_owned_borrow(self):
        meter = AcquisitionFence(strict=True)
        with (
            self.assertRaises(AcquisitionFenceViolation),
            meter.enabled(),
            closing(sqlite3.connect(self.path, isolation_level=None)) as raw,
        ):
            owner = SQLiteConnectionOwner(self.path)
            provider = SimpleNamespace(path=self.path, connection_owner=owner)
            try:
                with (
                    meter.turn(provider),
                    meter.operation(
                        "worker.admission",
                        owner=self,
                        provider=provider,
                        budget_row="worker.admission",
                    ),
                    owner.connection(readonly=True),
                ):
                    raw.execute("UPDATE sample SET value=9")
            finally:
                owner.close()
        self.assertIn("unmanaged_acquisition", {r["code"] for r in meter.violations})
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT value FROM sample").fetchone()[0], 1)

    def test_foreign_coordination_database_is_attributed_and_counted(self):
        def work(_, __, ___):
            with closing(sqlite3.connect(":memory:", isolation_level=None)) as db:
                db.execute("SELECT 1").fetchall()
                db.execute("BEGIN")
                db.execute("SELECT 2").fetchall()
                db.execute("ROLLBACK")

        report = self.run_fence(work, strict=False)
        self.assertEqual(report["counts"]["database_units"], 2)
        self.assertEqual(report["counts"]["acquisitions"], 1)
        self.assertEqual(report["counts"]["executes"], 4)
        (row,) = report["acquisitions"]
        self.assertEqual(row["source"], "native")
        self.assertEqual(row["outcome"], "closed")
        self.assertFalse(row["selected_database"])
        self.assertEqual(report["counts"]["unattributed"], 0)
        self.assertEqual(
            {r["code"] for r in report["violations"]}, {"unmanaged_acquisition", "extra_snapshot"}
        )

    def test_disabled_product_hook_cannot_produce_valid_census(self):
        def work(_, owner, __):
            with (
                patch.dict(os.environ, {"BRANESPACE_RND_SQLITE_ACQUISITIONS": "0"}),
                owner.connection(),
            ):
                pass

        report = self.run_fence(work, strict=False)
        self.assertIn("missing_provider_hook", {r["code"] for r in report["violations"]})
        self.assertEqual(report["counts"]["database_units"], 1)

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

    def test_census_keeps_every_offender_and_extra_snapshot_visible(self):
        def work(_, owner, __):
            with owner.connection(readonly=True) as db:
                db.execute("SELECT value FROM sample").fetchall()
                db.execute("SELECT value FROM sample").fetchall()

        report = self.run_fence(work, strict=False)
        self.assertEqual(report["counts"]["acquisitions"], 1)
        self.assertEqual(report["counts"]["cuts"], 2)
        self.assertEqual(report["counts"]["unbudgeted"], 1)
        self.assertEqual(
            {r["code"] for r in report["violations"]}, {"unbudgeted_acquisition", "extra_snapshot"}
        )
        self.assertEqual(report["observer_errors"], {})
