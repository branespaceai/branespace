"""Regression for source/artifact identity separation; no real model or authority."""

import multiprocessing
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from .artifact_membership import FACET, SPACE, SlotDatabase, TwoSlotMembership, artifact_id
from .artifact_screen import canonical_source, exercise, exercise_two_slots, proposed_artifact
from .versioned_screen import SCOPES, expected


class ArtifactMembershipTests(unittest.TestCase):
    def test_identity_binds_every_lineage_field_and_exact_output_bytes(self):
        scope = SCOPES[0]
        original = proposed_artifact(scope, 0, "A")
        source = canonical_source(scope, 0, "A")
        variations = (
            (SCOPES[1], source, SPACE, FACET, original.payload),
            (scope, replace(source, source=1), SPACE, FACET, original.payload),
            (scope, replace(source, version="B"), SPACE, FACET, original.payload),
            (scope, replace(source, content_id="different"), SPACE, FACET, original.payload),
            (scope, source, "different", FACET, original.payload),
            (scope, source, SPACE, "different", original.payload),
            (scope, source, SPACE, FACET, b"x" * 64),
        )
        self.assertEqual(len({artifact_id(*values) for values in variations}), len(variations))
        self.assertTrue(all(artifact_id(*values) != original.identity for values in variations))

    def test_screen_preserves_old_outputs_and_reclaims_exact_artifact_custody(self):
        with tempfile.TemporaryDirectory(prefix="brane-vector-artifact-test-") as directory:
            result = exercise(32, Path(directory) / "screen.sqlite")
        self.assertEqual(result["correctness"], "passed")
        self.assertEqual(result["failures"], [])
        self.assertEqual(result["ordinary"]["total"]["payload_insert"], 32)
        self.assertLessEqual(result["ordinary"]["peak_metadata_writes"], 24)
        self.assertLessEqual(result["ordinary_reclamation"]["peak_metadata_writes"], 16)
        self.assertEqual(result["ordinary"]["total"].get("payload_bytes_returned", 0), 0)
        for counts in result["after_pin_release"].values():
            self.assertEqual(counts["artifacts"], counts["payloads"])


def _holding_reader(path, binding, pipe):
    db = SlotDatabase(Path(path))
    candidate = TwoSlotMembership(db, canonical_source)
    try:
        with candidate.query(binding) as read:
            first = read()
            pipe.send(("entered", len(first)))
            if not pipe.poll(10) or pipe.recv() != "resume":
                raise AssertionError("Reader barrier was not released")
            assert read() == first
        try:
            candidate.release_current(binding)
        except ValueError:
            pipe.send(("retired", True))
        else:
            pipe.send(("retired", False))
    except BaseException as error:
        pipe.send(("error", type(error).__name__))
    finally:
        db.close()
        pipe.close()


class TwoSlotTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="brane-vector-slots-test-")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "slots.sqlite"
        self.db = SlotDatabase(self.path)
        self.addCleanup(self.db.close)
        self.candidate = TwoSlotMembership(self.db, canonical_source)
        self.scope = SCOPES[0]
        self.candidate.initialize(self.scope, expected(self.scope, dict.fromkeys(range(256), "A")))

    def mutate(self, source, version):
        self.candidate.mutate(
            self.scope, source, version, self.candidate.head(self.scope).source_revision
        )

    def publish(self, source, version):
        generation = self.candidate.stage(
            self.scope, {source: proposed_artifact(self.scope, source, version)}
        )
        self.candidate.publish(self.scope, generation)
        while self.candidate.reclaim(self.scope):
            pass
        return generation

    def test_frozen_ordinary_screen_charges_both_slots(self):
        result = exercise_two_slots(32, Path(self.directory.name) / "screen.sqlite")
        self.assertEqual(result["failures"], [])
        self.assertEqual(result["placements"], 224)
        self.assertEqual(
            result["maintenance_callbacks_including_final_catchup"]["total"]["serving_delete"], 64
        )
        self.assertEqual(
            result["maintenance_callbacks_including_final_catchup"]["total"].get(
                "payload_bytes_returned", 0
            ),
            0,
        )

    def test_cross_process_reader_prevents_reuse_but_not_source_crud(self):
        binding = self.candidate.binding(self.scope)
        context = multiprocessing.get_context("spawn")
        parent, child = context.Pipe()
        process = context.Process(target=_holding_reader, args=(str(self.path), binding, child))
        process.start()
        child.close()
        try:
            self.assertTrue(parent.poll(10))
            self.assertEqual(parent.recv(), ("entered", 256))
            self.mutate(0, "B")
            self.publish(0, "B")
            self.mutate(1, "B")
            with self.db.window() as busy, self.assertRaisesRegex(ValueError, "busy"):
                self.candidate.begin(self.scope)
            self.assertEqual(
                sum(
                    busy.counts[k]
                    for k in busy.counts
                    if k.endswith(("insert", "update", "delete"))
                ),
                0,
            )
            self.mutate(2, "B")
            self.assertEqual(self.db.read("SELECT COUNT(*) FROM slots"), [(2,)])
            parent.send("resume")
            self.assertTrue(parent.poll(10))
            self.assertEqual(parent.recv(), ("retired", True))
            process.join(5)
            self.assertEqual(process.exitcode, 0)
            generation = self.candidate.stage(
                self.scope, {i: proposed_artifact(self.scope, i, "B") for i in (1, 2)}
            )
            self.candidate.publish(self.scope, generation)
            with self.assertRaises(ValueError), self.candidate.query(binding):
                pass
            with self.candidate.query(self.candidate.binding(self.scope)) as read:
                self.assertEqual(len(read()), 256)
            with self.assertRaisesRegex(ValueError, "retired"):
                read()
        finally:
            if process.is_alive():
                process.terminate()
                process.join(5)
            parent.close()

    def test_unsettled_cleanup_retains_guard_until_connection_is_closed(self):
        reader = SlotDatabase(self.path)
        self.addCleanup(reader.close)
        candidate = TwoSlotMembership(reader, canonical_source)
        binding = candidate.binding(self.scope)
        execute = reader.execute

        def fail_rollback(statement, parameters=()):
            if statement == "ROLLBACK":
                raise RuntimeError("injected rollback failure")
            return execute(statement, parameters)

        with (
            patch.object(reader, "execute", side_effect=fail_rollback),
            self.assertRaisesRegex(LookupError, "primary") as raised,
            candidate.query(binding) as read,
        ):
            read()
            raise LookupError("primary")
        self.assertTrue(reader.connection.in_transaction)
        self.assertEqual(
            raised.exception.__notes__,
            ["Research query cleanup was not confirmed; guard retained."],
        )
        self.mutate(0, "B")
        self.publish(0, "B")
        self.mutate(1, "B")
        with self.assertRaisesRegex(ValueError, "busy"):
            self.candidate.begin(self.scope)
        reader.close()
        self.publish(1, "B")

    def test_unknown_retains_full_multibatch_bytes_after_reopen(self):
        for source in range(128):
            self.mutate(source, "B")
        generation = self.candidate.begin(self.scope)
        self.assertTrue(self.candidate.catchup_page(self.scope, generation))
        for start in range(0, 96, 32):
            self.candidate.apply_page(
                self.scope,
                generation,
                {i: proposed_artifact(self.scope, i, "B") for i in range(start, start + 32)},
            )
        self.candidate.unknown(self.scope, generation)
        reopened = SlotDatabase(self.path)
        self.addCleanup(reopened.close)
        candidate = TwoSlotMembership(reopened, canonical_source)
        self.assertEqual(reopened.read("SELECT bytes FROM operations"), [(96 * 64,)])
        self.assertEqual(reopened.read("SELECT COUNT(*) FROM pending"), [(96,)])
        with self.assertRaises(ValueError):
            candidate.begin(self.scope)
        with self.assertRaises(ValueError):
            candidate.abandon(self.scope, generation)
        while candidate.reclaim(self.scope):
            pass
        self.assertEqual(reopened.read("SELECT COUNT(*) FROM payloads"), [(256 + 96,)])
        with self.assertRaises(ValueError), candidate.query(candidate.binding(self.scope)):
            pass

    def test_large_pin_survives_shrink_and_retires_in_bounded_pages(self):
        self.candidate.pin(self.scope, 0)
        for source in range(32, 256):
            self.mutate(source, None)
        generation = self.candidate.stage(self.scope, dict.fromkeys(range(32, 256)))
        self.candidate.publish(self.scope, generation)
        while not self.candidate.drain_standby_page(self.scope):
            pass
        while self.candidate.reclaim(self.scope):
            pass
        reopened = SlotDatabase(self.path)
        self.addCleanup(reopened.close)
        candidate = TwoSlotMembership(reopened, canonical_source)
        self.assertEqual(len(candidate.inspect_membership(self.scope, 0)), 256)
        self.assertEqual(
            reopened.read("SELECT COUNT(*),SUM(length(data)) FROM payloads"), [(256, 256 * 64)]
        )
        with reopened.window() as release:
            candidate.release_pin(self.scope, 0)
        self.assertEqual(release.counts["metadata_update"], 1)
        pages = []
        while True:
            with reopened.window() as page:
                remaining = candidate.reclaim(self.scope)
            pages.append(page.report())
            if not remaining:
                break
            self.assertLess(len(pages), 32)
        self.assertEqual(sum(p.get("payload_delete", 0) for p in pages), 224)
        self.assertLessEqual(max(p.get("payload_delete", 0) for p in pages), 32)
        self.assertEqual(reopened.read("SELECT COUNT(*) FROM payloads"), [(32,)])
        self.assertEqual(reopened.read("SELECT COUNT(*) FROM serving"), [(64,)])

    def test_source_grant_competitor_and_forged_artifact_are_rejected(self):
        self.mutate(0, "B")
        generation = self.candidate.begin(self.scope)
        self.assertTrue(self.candidate.catchup_page(self.scope, generation))
        with self.assertRaises(ValueError):
            self.candidate.begin(self.scope)
        artifact = proposed_artifact(self.scope, 0, "B")
        with self.assertRaises(ValueError):
            self.candidate.apply_page(
                self.scope, generation, {0: replace(artifact, payload=b"x" * 64)}
            )
        with self.assertRaises(ValueError):
            self.candidate.apply_page(
                self.scope, generation, {0: proposed_artifact(SCOPES[1], 0, "B")}
            )
        self.candidate.apply_page(self.scope, generation, {0: artifact})
        self.candidate.seal(self.scope, generation)
        self.candidate.change_authority(self.scope, True)
        with self.assertRaises(ValueError):
            self.candidate.publish(self.scope, generation)
        self.candidate.abandon(self.scope, generation)
        while self.candidate.reclaim(self.scope):
            pass
        generation = self.candidate.stage(self.scope, {0: artifact})
        self.mutate(0, "A")
        with self.assertRaises(ValueError):
            self.candidate.publish(self.scope, generation)
        self.candidate.abandon(self.scope, generation)

    def test_two_distinct_historical_outputs_survive_both_slots_reuse_and_reopen(self):
        self.candidate.pin(self.scope, 0)
        self.mutate(0, "B")
        pinned = self.publish(0, "B")
        self.candidate.pin(self.scope, pinned)
        for version in ("C", "D", "E"):
            self.mutate(0, version)
            self.publish(0, version)
        reopened = SlotDatabase(self.path)
        self.addCleanup(reopened.close)
        candidate = TwoSlotMembership(reopened, canonical_source)
        self.assertEqual(
            candidate.inspect_membership(self.scope, 0)[0][1:],
            ("A", proposed_artifact(self.scope, 0, "A").payload),
        )
        self.assertEqual(
            candidate.inspect_membership(self.scope, pinned)[0][1:],
            ("B", proposed_artifact(self.scope, 0, "B").payload),
        )
        candidate.release_pin(self.scope, 0)
        while candidate.reclaim(self.scope):
            pass
        candidate.cache.clear()
        self.assertEqual(candidate.inspect_membership(self.scope, pinned)[0][1], "B")
        with candidate.query(candidate.binding(self.scope)) as read:
            self.assertEqual(read()[0][2], proposed_artifact(self.scope, 0, "E").payload)

    def test_cleanup_backlog_blocks_new_work_before_more_intervals_accumulate(self):
        self.mutate(0, "B")
        generation = self.candidate.stage(self.scope, {0: proposed_artifact(self.scope, 0, "B")})
        self.candidate.publish(self.scope, generation)
        self.mutate(0, "A")
        with self.assertRaisesRegex(ValueError, "cleanup"):
            self.candidate.begin(self.scope)
        while self.candidate.reclaim(self.scope):
            pass
        self.publish(0, "A")


if __name__ == "__main__":
    unittest.main()
