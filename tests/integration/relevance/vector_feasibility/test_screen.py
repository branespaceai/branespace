"""Regression checks for prototype custody and honest physical-work accounting."""

import tempfile
import unittest
from pathlib import Path

from .prototypes import Database, FourSegments, Representation, SharedMembership
from .screen import run_case, vector


class VectorFeasibilityTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def store(self, strategy):
        database = Database(self.directory / "fixture.sqlite3")
        self.addCleanup(database.close)
        store = strategy(database)
        store.initialize((vector(0), vector(1)))
        return database, store

    def test_trigger_meter_counts_insert_select_and_rollback_work(self):
        database, store = self.store(Representation)
        with database.window() as measured:
            staged = store.stage((vector(2),))
        self.assertEqual(measured.counts["payload_insert"], 3)
        self.assertEqual(measured.counts["payload_insert_bytes"], 3 * 64)
        self.assertGreater(measured.counts["vm_steps"], 0)
        self.assertEqual(store.read_view(0), (vector(0), vector(1)))
        before = store.live_counts()
        with (
            database.window() as rolled_back,
            self.assertRaisesRegex(RuntimeError, "rollback"),
            database.transaction(),
        ):
            database.execute("INSERT INTO payloads VALUES (?,?,?)", (staged, *vector(3)))
            raise RuntimeError("rollback")
        self.assertEqual(rolled_back.counts["payload_insert"], 1)
        self.assertEqual(store.live_counts(), before)

    def test_pending_capacity_stale_base_and_unknown_are_not_implicit_success(self):
        database, store = self.store(SharedMembership)
        first = store.stage((vector(2),))
        second = store.stage((vector(3),))
        before = store.live_counts()
        with database.window() as refused, self.assertRaisesRegex(ValueError, "capacity"):
            store.stage((vector(4),))
        self.assertEqual(refused.counts["payload_insert"], 0)
        self.assertEqual(store.live_counts(), before)
        store.publish(first)
        with self.assertRaisesRegex(ValueError, "base changed"):
            store.publish(second)
        self.assertEqual(store.read_view(first), (vector(0), vector(1), vector(2)))
        store.abandon(second)
        uncertain = store.stage((vector(4),))
        other = store.stage((vector(5),))
        store.unknown(uncertain)
        with self.assertRaisesRegex(ValueError, "fences publication"):
            store.publish(other)
        with self.assertRaisesRegex(ValueError, "staged operation"):
            store.abandon(uncertain)
        store.reclaim()
        store.cache.clear()
        self.assertEqual(store.read_view(first), (vector(0), vector(1), vector(2)))
        self.assertEqual(
            database.read("SELECT state FROM generations WHERE id=?", (uncertain,)),
            [("unknown",)],
        )

    def test_shared_append_screen_preserves_pins_and_has_delta_work(self):
        result = run_case(SharedMembership, 16, self.directory)
        self.assertEqual(result["status"], "passed_sqlite_append_screen")
        self.assertEqual(result["payload_inserts_per_new_vector"], 1)
        self.assertEqual(result["ordinary"]["peak"]["payload_insert"], 1)
        self.assertEqual(result["warm_two_reads"].get("payload_bytes_returned", 0), 0)
        self.assertEqual(result["retained_after_pin_release"]["payloads"], 81)
        self.assertEqual(result["retained_after_pin_release"]["generations"], 2)

    def test_baseline_and_frozen_segment_policy_are_rejected_honestly(self):
        for strategy in (Representation, FourSegments):
            with self.subTest(strategy=strategy.name):
                result = run_case(strategy, 16, self.directory)
                self.assertEqual(result["correctness"], "passed")
                self.assertEqual(result["status"], "rejected")
                self.assertIn("payload_write_amplification", result["rejections"])
                self.assertGreater(result["payload_inserts_per_new_vector"], 4)
                self.assertLessEqual(result["peak_query_fanout"], 4)
                if strategy is FourSegments:
                    self.assertGreater(result["compaction"]["total"]["payload_insert"], 0)


if __name__ == "__main__":
    unittest.main()
