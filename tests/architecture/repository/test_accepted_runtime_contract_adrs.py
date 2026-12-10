from __future__ import annotations

import unittest

from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    ONBOARDING_RUNTIME_PLUGIN_IDS,
)
from tests.support.architecture.adr_corpus import (
    ADR_ALLOWED_STATUSES,
    ADR_DIRECTORY,
    GATE1_CONSOLIDATED_ADR_NUMBERS,
    adr_records,
    adr_status,
    proposed_decision_numbers,
    spine_former_id_rows,
)


class ProjectMetadataTests(unittest.TestCase):
    def test_onboarding_expansion_keeps_its_exact_closed_runtime_set(self) -> None:
        expected_registration_only_plugin_ids = frozenset(
            {
                "ai.branespace.core.agentic_engine",
                "ai.branespace.context.compaction",
                "ai.branespace.provider.openai",
                "ai.branespace.provider.ollama",
                "ai.branespace.provider.vllm",
                "ai.branespace.provider.gemini",
                "ai.branespace.provider.bedrock",
                "ai.branespace.provider.azure",
                "ai.branespace.provider.vertex",
                "ai.branespace.provider.cloudflare",
                "ai.branespace.provider.deepseek",
                "ai.branespace.provider.groq",
                "ai.branespace.provider.lmstudio",
                "ai.branespace.provider.mistral",
                "ai.branespace.provider.openrouter",
                "ai.branespace.provider.xai",
                "ai.branespace.provider.anthropic",
                "ai.branespace.relevance.local_vector",
                "ai.branespace.scheduler.local",
            }
        )
        self.assertEqual(
            ONBOARDING_RUNTIME_PLUGIN_IDS,
            expected_registration_only_plugin_ids
            | {
                "ai.branespace.memory.local_vector",
                "ai.branespace.provider.computer.local_macos",
                "ai.branespace.provider.computer.local_windows",
                "ai.branespace.provider.computer.local_linux",
            },
        )

    def test_consolidated_decision_spine_matches_accepted_domain_anchors(self) -> None:
        records = adr_records()
        numbers = {number for number, _, _ in records}
        self.assertTrue(GATE1_CONSOLIDATED_ADR_NUMBERS.issubset(numbers))
        for _, path, contents in records:
            self.assertIn(adr_status(contents), ADR_ALLOWED_STATUSES, path)
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        accepted_numbers = {
            number for number, _, contents in records if adr_status(contents) == "Accepted"
        }
        proposed_numbers = {
            number for number, _, contents in records if adr_status(contents) == "Proposed"
        }
        self.assertEqual({anchor for anchor, _ in spine_former_id_rows(register)}, accepted_numbers)
        self.assertEqual(set(proposed_decision_numbers(register)), proposed_numbers)


if __name__ == "__main__":
    unittest.main()
