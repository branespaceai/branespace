"""Accepted optional model-input composition preserves existing package boundaries."""

from __future__ import annotations

import json
import re
import unittest

from branespace.kernel.domain.agents.sequential.contracts import sequential_lifecycle_contracts
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_status,
    markdown_section,
)


class ModelInputCompositionAdrTests(unittest.TestCase):
    def setUp(self):
        self.adr159 = next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text()
        self.adr123 = next(ADR_DIRECTORY.rglob("ADR-123-*.md")).read_text()
        self.register = (ADR_DIRECTORY / "README.md").read_text()
        self.companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        self.section = self.companion.split(
            "### Optional ordered-text composition (amended 2026-09-16)\n", 1
        )[1].split("\n## ", 1)[0]

    def test_amendment_is_accepted_reciprocal_and_scoped_to_existing_profiles(self):
        for text in (self.adr159, self.adr123):
            self.assertEqual(adr_status(text), "Accepted")
            self.assertIn("2026-09-16", markdown_section(text, "Status"))
        self.assertIn("123", adr_declared_amendment_targets(self.adr159))
        self.assertIn("Amended by ADR-159", markdown_section(self.adr123, "Status"))
        self.assertIn(
            "2026-09-16 ordered-text composition amendment",
            markdown_section(self.register, "Current Decision Spine"),
        )
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            self.assertIn(f"`{profile}`", self.section)
        original = (
            ADR_DIRECTORY
            / "companions/2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("It does not change this flat callback, its selection v1", original)

    def test_optional_callback_preserves_custody_and_shares_the_existing_protocol(self):
        text = " ".join(self.section.split())
        for clause in (
            "branespace.plugin_api.runtime.agent_model_input_v1.AgentModelInputContextV1",
            "invoke_bound_composed_tool_model_inference(layout, generation, transcript=None)",
            "The IPC operation is `tool_model_composed_inference`",
            "exactly `layout`, `generation`, and `transcript_ordinal`",
            "share the existing model-call/proposal/result counters",
            "callback result v2 and callback error v2",
            "callback error role is exactly `tool_model_composed_inference`",
            "The IPC response retains the exact requested operation and ordinal",
            "same deferred result custody, final delivery window",
            'joined with exactly `"\\n\\n"`',
            "appends the unchanged admitted artifact blocks in their existing order",
            "composition itself authorizes no context omission or automatic retry",
            "introduces no new aggregate text cutoff or token-capacity guarantee",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, text)

    def test_selection_v2_adds_only_explicit_composition_to_original_provenance(self):
        spec = json.loads(re.search(r"```json\n(.*?)\n```", self.section, re.DOTALL)[1])
        self.assertEqual(spec["schema_id"], "agent.run.sequential.model_input_selection.v2")
        self.assertEqual(spec["schema_version"], 2)
        self.assertEqual(spec["text_composition"], "ordered_text.v1")
        self.assertEqual(
            set(spec["fields"]),
            sequential_lifecycle_contracts._MODEL_INPUT_SELECTION_FIELDS | {"text_composition"},
        )
        self.assertEqual(len(spec["fields"]), len(set(spec["fields"])))
        text = " ".join(self.section.split())
        for clause in (
            "exact canonical completed Recall Move",
            "unchanged model intent links that exact event",
            "Flat calls keep exact selection v1",
            "historical v1 facts are never upgraded",
            "No raw text, artifact bytes or opaque handle is persisted",
        ):
            self.assertIn(clause, text)


if __name__ == "__main__":
    unittest.main()
