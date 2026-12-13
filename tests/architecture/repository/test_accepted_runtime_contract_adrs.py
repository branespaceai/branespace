from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    onboarding_runtime_plugin_ids,
)
from branespace.app.services.onboarding.provider_catalog import (
    _read_onboarding_provider_policy_bytes,
    onboarding_provider_policy,
    parse_onboarding_provider_policy,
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
        expected_non_model = frozenset(
            {
                "ai.branespace.core.agentic_engine",
                "ai.branespace.context.compaction",
                "ai.branespace.relevance.local_vector",
                "ai.branespace.scheduler.local",
                "ai.branespace.memory.local_vector",
                "ai.branespace.provider.computer.local_macos",
                "ai.branespace.provider.computer.local_windows",
                "ai.branespace.provider.computer.local_linux",
            }
        )
        self.assertEqual(
            onboarding_runtime_plugin_ids(),
            expected_registration_only_plugin_ids
            | {
                "ai.branespace.memory.local_vector",
                "ai.branespace.provider.computer.local_macos",
                "ai.branespace.provider.computer.local_windows",
                "ai.branespace.provider.computer.local_linux",
            },
        )
        policy = onboarding_provider_policy()
        self.assertEqual(len(policy.starter_providers), 9)
        self.assertEqual(len(policy.catalog_providers), 6)
        raw_doc = json.loads(_read_onboarding_provider_policy_bytes().decode("utf-8"))
        sixteenth = dict(raw_doc["providers"][0])
        sixteenth.update(
            provider_key="sixteenth",
            label="Sixteenth Fixture",
            tier="optional",
            plugin_id="ai.branespace.provider.sixteenth",
            connection_type_id="ai.branespace.provider.sixteenth.connection.account",
            model_provider_id="ai.branespace.provider.sixteenth.default",
            embedding_provider_id=None,
        )
        raw_doc["providers"].append(sixteenth)
        extended = parse_onboarding_provider_policy(json.dumps(raw_doc).encode("utf-8"))
        with patch(
            "branespace.app.services.extensions.runtime.mounted.onboarding_expansion."
            "onboarding_provider_policy",
            return_value=extended,
        ):
            expanded_ids = onboarding_runtime_plugin_ids()
        self.assertIn("ai.branespace.provider.sixteenth", expanded_ids)
        self.assertEqual(expanded_ids - frozenset(extended.by_plugin_id), expected_non_model)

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
