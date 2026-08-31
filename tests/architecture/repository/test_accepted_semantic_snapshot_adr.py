from __future__ import annotations

import re
import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    markdown_section,
)

ADR_FILE = (
    ADR_DIRECTORY
    / "ADR-155-query-scoped-whole-conversation-semantic-snapshot-and-cursor-pagination-boundary.md"
)
AMENDMENT_TARGETS = {"004", "140", "151", "154"}


class AcceptedSemanticSnapshotAdrTests(unittest.TestCase):
    def test_adr_is_accepted_bounded_and_reciprocal(self) -> None:
        adr = ADR_FILE.read_text(encoding="utf-8")
        records = {number: contents for number, _, contents in adr_records()}

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(adr), AMENDMENT_TARGETS)
        self.assertNotIn("Normative companion:", markdown_section(adr, "Status"))
        self.assertLessEqual(len(adr.splitlines()), 300)

        for target in AMENDMENT_TARGETS:
            with self.subTest(target=target):
                self.assertIn(
                    "Amended by ADR-155 on 2026-08-31",
                    markdown_section(records[target], "Status"),
                )
        self.assertNotIn(
            "Amended by ADR-155",
            markdown_section(records["143"], "Status"),
        )

    def test_contracts_streaming_state_and_pagination_are_exact(self) -> None:
        decision = " ".join(
            markdown_section(ADR_FILE.read_text(encoding="utf-8"), "Decision").split()
        )
        required_clauses = (
            "spatial.semantic_neighborhood.rank.v2",
            "spatial.semantic_neighborhood.rank.request.v2",
            "spatial.semantic_neighborhood.rank.response.v2",
            "spatial.semantic_neighborhood.v2",
            "spatial.semantic_record_neighborhood.rank.v2",
            "spatial.semantic_record_neighborhood.rank.request.v2",
            "spatial.semantic_record_neighborhood.rank.response.v2",
            "spatial.semantic_record_neighborhood.v2",
            "remain immutable and live for their existing callers",
            "enumerates every eligible object-backed text message",
            "at most sixteen messages and 64 KiB",
            "newest-turn, message-count, or whole-focus byte cutoff",
            "Every eligible message must be acknowledged exactly once",
            "Each lane owns a distinct provider snapshot",
            "open -> accumulating -> ready -> closed",
            "Provider snapshot state is memory-only, bounded, and disposable",
            "no durable table, file, object, event, brane, relation, Job, checkpoint",
            "at-most-256-message candidate universe",
            "at-most-256-record current universe",
            "provider-authored diversified order",
            "must preserve v2 rank",
            "contains at most the admitted 256 targets",
            "`page_size` from one through twenty-four",
            "authority-verified `no-store` POST body",
            "provider and plugin release, runtime artifact, v2 contract and digest",
            "focus session and watermark, candidate or composite authority watermark",
            "fails closed without provider invocation, fallback, offset scan",
            "there is no private deletion or rebuild queue",
            "bounded **Load more** interaction",
        )
        for clause in required_clauses:
            with self.subTest(clause=clause):
                self.assertIn(clause, decision)

        self.assertNotIn("duplicate source", decision)
        self.assertNotIn("infinite scrolling", decision)
        self.assertNotIn("durable semantic index is admitted", decision)

    def test_register_spine_and_numbering_are_current(self) -> None:
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        legacy_map = (ADR_DIRECTORY / "LEGACY-MAP.md").read_text(encoding="utf-8")
        spine = markdown_section(register, "Current Decision Spine")

        self.assertRegex(spine, re.compile(r"ADR-151\s*->\s*ADR-155"))
        self.assertRegex(spine, re.compile(r"ADR-143\s*->\s*ADR-155"))
        self.assertRegex(spine, re.compile(r"ADR-154\s*->\s*ADR-155"))
        self.assertRegex(spine, re.compile(r"ADR-148\s*->\s*ADR-155"))
        self.assertIn("The next eligible number is `156`", " ".join(register.split()))
        self.assertIn("The next eligible number is `156`", " ".join(legacy_map.split()))


if __name__ == "__main__":
    unittest.main()
