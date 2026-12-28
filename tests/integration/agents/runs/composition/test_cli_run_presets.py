from __future__ import annotations

import unittest

from branespace.app.services.agents.composition_presets import (
    get_agent_run_composition_preset,
    list_agent_run_composition_presets,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
)
from tests.support.substrate.cli import (
    LocalCliTestCase,
    assert_preset_help,
    assert_preset_lifecycle,
)


class CliAgentRunCompositionPresetTests(LocalCliTestCase):
    def test_model_only_parser_fix_keeps_unknown_options_and_other_families_closed(self):
        for argv in (
            ["agent-runs", "presets", "create", "--private-invalid=sentinel"],
            ["agent-runs", "sequential-presets", "create", "--help"],
            ["agent-runs", "sequential-presets", "replace", "--help"],
        ):
            with self.subTest(argv=argv):
                code, _stdout, stderr = self.run_cli(argv)
                self.assertEqual(code, 2)
                self.assertNotIn("sentinel", stderr)

    def test_cli_exposes_same_family_specific_commands(self) -> None:
        assert_preset_lifecycle(
            self,
            "agent-runs",
            display_name="Local starter",
            create=document_args(),
            replace=document_args(display_name="Updated", model_id="qwen3:8b"),
            list_presets=list_agent_run_composition_presets,
            get_preset=get_agent_run_composition_preset,
            matches_event=lambda event: event.source == AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
        )

    def test_cli_help_names_the_closed_model_only_preset_family(self) -> None:
        assert_preset_help(self, "agent-runs")


def document_args(
    *,
    display_name: str = "Local starter",
    model_id: str = "llama3.2",
) -> list[str]:
    return [
        "--display-name",
        display_name,
        "--agent-provider-id",
        "ai.branespace.agent.single_move.default",
        "--agent-provider-plugin-id",
        "ai.branespace.agent.single_move",
        "--model-provider-id",
        "ai.branespace.provider.ollama.default",
        "--model-provider-plugin-id",
        "ai.branespace.provider.ollama",
        "--model-id",
        model_id,
    ]


if __name__ == "__main__":
    unittest.main()
