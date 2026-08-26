from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.app.services.sequential_agent_run_composition_presets import (
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore

COMPUTER_RESOURCE = "00000000-0000-4000-8000-000000000001"


class CliSequentialAgentRunCompositionPresetTests(unittest.TestCase):
    def test_cli_exposes_full_profile_family_with_memory_and_default_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            create_code, create_stdout, create_stderr = run_cli(
                [
                    "agent-runs",
                    "sequential-presets",
                    "create",
                    *document_args(memory_mode="bound"),
                    "--home",
                    str(app_home),
                ]
            )
            created = list_sequential_agent_run_composition_presets(home=app_home).presets[0]
            replace_code, _, replace_stderr = run_cli(
                [
                    "agent-runs",
                    "sequential-presets",
                    "replace",
                    created.preset_id,
                    "--expected-revision",
                    created.revision,
                    *document_args(display_name="Private workspace"),
                    "--home",
                    str(app_home),
                ]
            )
            replaced = get_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=created.preset_id,
            )
            default_code, default_stdout, default_stderr = run_cli(
                [
                    "agent-runs",
                    "sequential-presets",
                    "set-default",
                    created.preset_id,
                    "--expected-revision",
                    replaced.revision,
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
                    created.preset_id,
                    "--expected-revision",
                    replaced.revision,
                    "--home",
                    str(app_home),
                ]
            )
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(create_code, 0, create_stderr)
        self.assertIn("memory_mode: bound", create_stdout)
        self.assertIn("memory_scope_id: research", create_stdout)
        self.assertEqual(replace_code, 0, replace_stderr)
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

    def test_cli_help_names_the_full_sequential_profile_family(self) -> None:
        code, stdout, stderr = run_cli(["agent-runs", "sequential-presets", "--help"])
        self.assertEqual(code, 0, stderr)
        for command in (
            "list",
            "show",
            "create",
            "replace",
            "delete",
            "set-default",
            "clear-default",
        ):
            self.assertIn(command, stdout)


def document_args(
    *,
    display_name: str = "Autonomous workspace",
    memory_mode: str = "disabled",
) -> list[str]:
    args = [
        "--display-name",
        display_name,
        "--agent-provider-id",
        "ai.branespace.core.agentic_engine.agent_run",
        "--agent-provider-plugin-id",
        "ai.branespace.core.agentic_engine",
        "--model-provider-id",
        "ai.branespace.provider.openai.default",
        "--model-provider-plugin-id",
        "ai.branespace.provider.openai",
        "--model-id",
        "gpt-5.6",
        "--memory-mode",
        memory_mode,
        "--computer-resource-reference",
        COMPUTER_RESOURCE,
    ]
    if memory_mode == "bound":
        args.extend(
            [
                "--memory-plugin-id",
                "ai.branespace.memory.default",
                "--memory-recall-provider-id",
                "ai.branespace.memory.default.recall",
                "--memory-observe-provider-id",
                "ai.branespace.memory.default.observe",
                "--memory-scope-id",
                "research",
            ]
        )
    return args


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
