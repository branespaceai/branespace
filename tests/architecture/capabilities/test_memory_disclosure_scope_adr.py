"""Memory consent changes disclosure intent without changing execution authority."""

import re
import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_status,
    markdown_section,
)


class MemoryDisclosureScopeAdrTests(unittest.TestCase):
    def setUp(self):
        self.owner = next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text()
        self.companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        self.section = self.companion.split(
            "### Semantic Memory disclosure intent (amended 2026-09-30)", 1
        )[1].split("### Per-tool authority and informed approval", 1)[0]
        self.text = " ".join(self.section.split())

    def test_existing_owner_and_reciprocal_authority_remain_bounded(self):
        self.assertEqual(adr_status(self.owner), "Accepted")
        self.assertLess(len(self.owner.splitlines()), 450)
        self.assertTrue({"121", "163"} <= adr_declared_amendment_targets(self.owner))
        self.assertEqual(self.owner.count("Normative companion:"), 1)
        for number in (121, 163):
            record = next(ADR_DIRECTORY.rglob(f"ADR-{number}-*.md")).read_text()
            self.assertEqual(adr_status(record), "Accepted")
            self.assertIn("2026-09-30", markdown_section(record, "Status"))
            self.assertIn("Amended by ADR-159", markdown_section(record, "Status"))
        register = (ADR_DIRECTORY / "README.md").read_text()
        self.assertIn("2026-09-30 amendment, coordinated with ADR-121/163", register)

    def test_projection_exclusions_and_semantic_consent_are_explicit(self):
        fields = re.search(r"```text\n(.*?)\n```", self.section, re.DOTALL).group(1)
        self.assertEqual(
            fields.splitlines(),
            [
                "memory_recall_binding_digest",
                "memory_recall_authority_scope_digest",
                "memory_observe_binding_digest",
                "memory_observe_authority_scope_digest",
            ],
        )
        for phrase in (
            "agent.run.conversation_context_egress_authority_scope.v5",
            "agent_run_disclosure_binding_v2_digest",
            "FunctionToolMemoryDisclosureEvidence",
            "agent.run.function_tool_disclosure_binding.v2",
            "mode=prospective_embedding",
            "mode=exact",
            "absent query requires the empty-establishment v2 parent",
            "absent target never manufactures future authority",
            "query-only embedding dependency in exact mode",
            "Later adding that dependency changes the context commitment",
            "must not promise future embedding merely because configured child grants are displayed",
            "three transient exclusions",
            "Every other field stays committed",
            "Disabled Memory requires no evidence",
            "independently validated Observe document target",
            "Mixed or inconsistent evidence",
            "no semantic or embedding call and discloses no input",
            "metadata-only revision or desired target A→B→A",
            "B never inherits A's consent",
            "invalidate old prepared objects even if later reversed",
            "Canonical grant status and revision are read independently",
            "revoked grants never revive",
            "explicit new v5 consent",
            "they never authorize v5",
            "No conversion, backfill, migration, copied grant or automatic authorization",
            "No monotonic intent counter",
        ):
            self.assertIn(phrase, self.text)


if __name__ == "__main__":
    unittest.main()
