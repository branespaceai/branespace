"""Focused regression for the separately frozen interval experiment."""

import tempfile
import unittest
from pathlib import Path

from .versioned import VersionDatabase, VersionedMembership
from .versioned_screen import SCOPES, exercise, expected, vector


class VersionedMembershipTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="brane-vector-membership-test-")
        self.addCleanup(self.temporary.cleanup)
        self.db = VersionDatabase(Path(self.temporary.name) / "test.sqlite")
        self.addCleanup(self.db.close)
        self.candidate = VersionedMembership(self.db)
        self.scope = SCOPES[0]
        self.candidate.initialize(self.scope, expected(self.scope, {0: "A", 1: "A"}))

    def publish(self, source, version):
        self.candidate.mutate(
            self.scope, source, version, self.candidate.head(self.scope).source_revision
        )
        generation = self.candidate.stage(
            self.scope,
            {source: (version, vector(self.scope, source, version) if version else None)},
        )
        self.candidate.publish(self.scope, generation)
        return generation

    def test_tombstone_pin_restore_and_cold_reclamation(self):
        candidate = self.candidate
        replacement = self.publish(0, "B")
        candidate.pin(self.scope, replacement)
        removed = self.publish(0, None)
        candidate.pin(self.scope, removed)
        restored = self.publish(0, "A")
        candidate.reclaim(self.scope)
        candidate.cache.clear()
        self.assertEqual(
            candidate.inspect_membership(self.scope, replacement),
            expected(self.scope, {0: "B", 1: "A"}),
        )
        self.assertEqual(
            candidate.inspect_membership(self.scope, removed), expected(self.scope, {1: "A"})
        )
        self.assertEqual(
            candidate.release_view(self.scope, restored), expected(self.scope, {0: "A", 1: "A"})
        )
        with self.assertRaises(ValueError):
            candidate.release_view(self.scope, replacement)
        candidate.release_pin(self.scope, replacement)
        candidate.release_pin(self.scope, removed)
        candidate.reclaim(self.scope)
        self.assertEqual(
            self.db.read("SELECT source,version FROM payloads ORDER BY source"),
            [(0, "A"), (1, "A")],
        )
        self.assertFalse(self.db.read("SELECT source FROM members WHERE finish IS NOT NULL"))

    def test_source_fence_is_checked_before_warm_cache(self):
        candidate = self.candidate
        candidate.release_view(self.scope, 0)
        candidate.mutate(self.scope, 0, None, 0)
        with self.db.window() as work, self.assertRaises(ValueError):
            candidate.release_view(self.scope, 0)
        self.assertEqual(work.counts["payload_bytes_returned"], 0)
        self.assertEqual(work.counts["rows_returned"], 1)
        with self.assertRaises(ValueError):
            candidate.mutate((self.scope[0], SCOPES[1][1]), 0, "B", 0)

    def test_backlog_refusal_preserves_explicit_source_changes(self):
        for revision in range(65):
            self.candidate.mutate(self.scope, 0, "A", revision)
        with self.assertRaisesRegex(ValueError, "backlog"):
            self.candidate.stage(self.scope, {0: ("A", vector(self.scope, 0, "A"))})
        self.assertEqual(self.db.read("SELECT COUNT(*) FROM changes"), [(65,)])
        self.assertEqual(self.db.read("SELECT id FROM generations"), [(0,)])

    def test_unknown_fences_competing_stage_and_keeps_its_payload(self):
        candidate = self.candidate
        candidate.mutate(self.scope, 0, "B", 0)
        targets = {0: ("B", vector(self.scope, 0, "B"))}
        unknown = candidate.stage(self.scope, targets)
        competing = candidate.stage(self.scope, targets)
        candidate.unknown(self.scope, unknown)
        with self.assertRaisesRegex(ValueError, "Unknown operation"):
            candidate.publish(self.scope, competing)
        candidate.abandon(self.scope, competing)
        candidate.reclaim(self.scope)
        candidate.cache.clear()
        self.assertEqual(
            candidate.inspect_membership(self.scope, 0), expected(self.scope, {0: "A", 1: "A"})
        )
        self.assertEqual(
            self.db.read("SELECT version FROM payloads WHERE source=0 ORDER BY version"),
            [("A",), ("B",)],
        )
        self.assertEqual(
            self.db.read("SELECT state FROM generations WHERE id=?", (unknown,)), [("unknown",)]
        )

    def test_screen_records_identity_failure_without_retuning(self):
        report = exercise(32, Path(self.temporary.name) / "screen.sqlite")
        self.assertEqual(report["membership_and_custody"], "passed")
        self.assertEqual(len(report["failures"]), 2)
        self.assertTrue(all("reclaimed version label" in error for error in report["failures"]))
        self.assertLessEqual(report["ordinary"]["peak_metadata_writes"], 24)
        self.assertLessEqual(report["ordinary_reclamation"]["peak_metadata_writes"], 16)
        self.assertEqual(report["ordinary"]["total"].get("payload_bytes_returned", 0), 0)
        self.assertEqual(report["ordinary"]["total"]["payload_insert"], 32)


if __name__ == "__main__":
    unittest.main()
