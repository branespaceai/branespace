"""Scheduling has one durable owner and a replaceable effect-free provider."""

import unittest
from pathlib import Path

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    markdown_section,
)


class AcceptedSchedulingAdrTests(unittest.TestCase):
    def test_accepted_choice_and_reciprocal_spine(self):
        records = {n: text for n, _, text in adr_records()}
        self.assertEqual(adr_status(records["172"]), "Accepted")
        self.assertEqual(
            adr_declared_amendment_targets(records["172"]),
            {"004", "123", "133", "134", "143", "159", "162", "171", "173"},
        )
        for n in adr_declared_amendment_targets(records["172"]):
            self.assertIn("Amended by ADR-172", markdown_section(records[n], "Status"))
        for gate in (
            "Concrete pressure",
            "Durability",
            "Alternatives",
            "Novelty",
            "Stability",
            "Ownership",
        ):
            self.assertIn(f"**{gate}:**", markdown_section(records["172"], "Admission Gate"))
        self.assertIn(
            "ADR-172",
            markdown_section((ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine"),
        )

    def test_personal_restoration_never_revives_scheduled_dispatch(self):
        records = {n: text for n, _, text in adr_records()}
        self.assertIn("172", adr_declared_amendment_targets(records["175"]))
        self.assertIn("Amended by ADR-175", markdown_section(records["172"], "Status"))
        for phrase in (
            "active-run capacity",
            "does not rewrite their outcomes",
            "Resume captures a new current-history definition",
            "missed runs stay skipped",
        ):
            self.assertIn(phrase, records["172"])

    def test_host_has_no_concrete_scheduler_dependency_or_generic_invoker(self):
        root = Path(__file__).resolve().parents[3]
        for base in (
            "branespace/app/services/agents/scheduling",
            "branespace/app/server/features/agents/scheduling",
        ):
            for path in (root / base).glob("*.py"):
                self.assertNotIn("ai.branespace.scheduler.local", path.read_text())
                self.assertNotIn("import scheduler_runtime", path.read_text())
        for relative in ("invocation_preflights/queries.py", "invocation_traces/commands.py"):
            self.assertIn(
                '"schedule.next"',
                (root / "branespace/app/services/governance/capabilities" / relative).read_text(),
            )
