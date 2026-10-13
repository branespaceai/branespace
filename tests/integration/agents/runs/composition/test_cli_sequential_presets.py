from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.app.services.agents.sequential_presets import (
    list_sequential_agent_run_composition_presets,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetDocumentV5,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from tests.integration.agents.runs.composition.test_http_sequential_presets import _seed_preset
from tests.support.substrate.home import initialized_home

PRESET_ID = "preset_11111111111111111111111111111111"
PRESET_REVISION = "rev_11111111111111111111111111111111"
COMPUTER_SELECTION_ID = "sha256:" + "1" * 64


class CliSequentialAgentRunCompositionPresetTests(unittest.TestCase):
    def test_cli_exposes_read_delete_and_default_administration_for_current_profiles(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir) / ".branespace")
            with closing(connect_database(database_path(app_home))) as connection:
                _seed_preset(
                    connection,
                    preset_id=PRESET_ID,
                    document=_current_document(),
                    revision=PRESET_REVISION,
                    timestamp="2026-09-05T12:00:00.000Z",
                )
                connection.commit()

            list_code, list_stdout, list_stderr = run_cli(
                [
                    "agent-runs",
                    "sequential-presets",
                    "list",
                    "--home",
                    str(app_home),
                ]
            )
            show_code, show_stdout, show_stderr = run_cli(
                [
                    "agent-runs",
                    "sequential-presets",
                    "show",
                    PRESET_ID,
                    "--home",
                    str(app_home),
                ]
            )
            default_code, default_stdout, default_stderr = run_cli(
                [
                    "agent-runs",
                    "sequential-presets",
                    "set-default",
                    PRESET_ID,
                    "--expected-revision",
                    PRESET_REVISION,
                    "--home",
                    str(app_home),
                ]
            )
            default = list_sequential_agent_run_composition_presets(home=app_home).default
            assert default is not None
            clear_code, clear_stdout, clear_stderr = run_cli(
                [
                    "agent-runs",
                    "sequential-presets",
                    "clear-default",
                    "--expected-preset-id",
                    default.preset_id,
                    "--expected-preset-revision",
                    default.preset_revision,
                    "--home",
                    str(app_home),
                ]
            )
            delete_code, delete_stdout, delete_stderr = run_cli(
                [
                    "agent-runs",
                    "sequential-presets",
                    "delete",
                    PRESET_ID,
                    "--expected-revision",
                    PRESET_REVISION,
                    "--home",
                    str(app_home),
                ]
            )
            with closing(connect_database(database_path(app_home))) as connection:
                events = tuple(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type.startswith(
                        "kernel.agent_run.sequential_composition_preset."
                    )
                )

        self.assertEqual(list_code, 0, list_stderr)
        self.assertIn(
            "family: agent.run.composition_preset.sequential_trusted_host.v5", list_stdout
        )
        self.assertIn(f"computer_selection_id: {COMPUTER_SELECTION_ID}", list_stdout)
        self.assertEqual(show_code, 0, show_stderr)
        self.assertIn("memory_mode: bound", show_stdout)
        self.assertIn("memory_scope_id: research", show_stdout)
        self.assertEqual(default_code, 0, default_stderr)
        self.assertIn("changed: yes", default_stdout)
        self.assertEqual(clear_code, 0, clear_stderr)
        self.assertIn("default: none", clear_stdout)
        self.assertEqual(delete_code, 0, delete_stderr)
        self.assertIn("status: deleted", delete_stdout)
        self.assertEqual(
            {event.payload["command_origin"] for event in events},
            {"local.cli"},
        )

    def test_cli_help_omits_writes_that_require_live_host_runtime_custody(self) -> None:
        code, stdout, stderr = run_cli(["agent-runs", "sequential-presets", "--help"])
        self.assertEqual(code, 0, stderr)
        self.assertIn("hosted System Profiles surface.", stdout)
        for command in (
            "list",
            "show",
            "delete",
            "set-default",
            "clear-default",
        ):
            self.assertIn(command, stdout)
        self.assertNotIn("{list,show,create", stdout)
        self.assertNotIn("    create ", stdout)
        self.assertNotIn("    replace ", stdout)

        for removed_command in ("create", "replace"):
            with self.subTest(removed_command=removed_command):
                removed_code, _, removed_stderr = run_cli(
                    ["agent-runs", "sequential-presets", removed_command]
                )
                self.assertEqual(removed_code, 2)
                self.assertEqual(
                    removed_stderr,
                    "branespace: error: unrecognized arguments for sensitive command.\n",
                )


def _current_document() -> SequentialAgentRunCompositionPresetDocumentV5:
    return SequentialAgentRunCompositionPresetDocumentV5(
        display_name="Autonomous workspace",
        agent_provider_id="ai.branespace.core.agentic_engine.agent_run",
        agent_provider_plugin_id="ai.branespace.core.agentic_engine",
        model_provider_id="ai.branespace.provider.openai.default",
        model_provider_plugin_id="ai.branespace.provider.openai",
        model_id="gpt-5.6",
        memory_mode="bound",
        memory_plugin_id="ai.branespace.memory.default",
        memory_recall_provider_id="ai.branespace.memory.default.recall",
        memory_observe_provider_id="ai.branespace.memory.default.observe",
        memory_scope_id="research",
        computer_selection_id=ComputerSelectionId(COMPUTER_SELECTION_ID),
        image_generation_provider_id=None,
        image_generation_provider_plugin_id=None,
        image_generation_model_id=None,
        web_search_provider_id=None,
        web_search_provider_plugin_id=None,
        web_search_model_id=None,
    )


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
        try:
            code = main(argv)
        except SystemExit as exc:
            code = int(exc.code)
    return code, stdout.getvalue(), stderr.getvalue()


if __name__ == "__main__":
    unittest.main()
