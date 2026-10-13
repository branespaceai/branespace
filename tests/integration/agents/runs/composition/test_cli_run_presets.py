from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.composition_presets import (
    get_agent_run_composition_preset,
    list_agent_run_composition_presets,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
)


class CliAgentRunCompositionPresetTests(unittest.TestCase):
    def test_model_only_parser_fix_keeps_unknown_options_and_other_families_closed(self):
        for argv in (
            ["agent-runs", "presets", "create", "--private-invalid=sentinel"],
            ["agent-runs", "sequential-presets", "create", "--help"],
            ["agent-runs", "sequential-presets", "replace", "--help"],
        ):
            with self.subTest(argv=argv):
                code, _stdout, stderr = run_cli(argv)
                self.assertEqual(code, 2)
                self.assertNotIn("sentinel", stderr)

    def test_cli_exposes_same_family_specific_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)

            create_code, create_stdout, create_stderr = run_cli(
                ["agent-runs", "presets", "create", *document_args(), "--home", str(app_home)]
            )
            created = list_agent_run_composition_presets(home=app_home).presets[0]
            list_code, list_stdout, list_stderr = run_cli(
                ["agent-runs", "presets", "list", "--home", str(app_home)]
            )
            replace_code, _, replace_stderr = run_cli(
                [
                    "agent-runs",
                    "presets",
                    "replace",
                    created.preset_id,
                    "--expected-revision",
                    created.revision,
                    *document_args(display_name="Updated", model_id="qwen3:8b"),
                    "--home",
                    str(app_home),
                ]
            )
            replaced = get_agent_run_composition_preset(
                home=app_home,
                preset_id=created.preset_id,
            )
            stale_code, _, stale_stderr = run_cli(
                [
                    "agent-runs",
                    "presets",
                    "set-default",
                    created.preset_id,
                    "--expected-revision",
                    created.revision,
                    "--home",
                    str(app_home),
                ]
            )
            default_code, default_stdout, default_stderr = run_cli(
                [
                    "agent-runs",
                    "presets",
                    "set-default",
                    created.preset_id,
                    "--expected-revision",
                    replaced.revision,
                    "--home",
                    str(app_home),
                ]
            )
            default = list_agent_run_composition_presets(home=app_home).default
            assert default is not None
            clear_code, clear_stdout, clear_stderr = run_cli(
                [
                    "agent-runs",
                    "presets",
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
                    "presets",
                    "delete",
                    created.preset_id,
                    "--expected-revision",
                    replaced.revision,
                    "--home",
                    str(app_home),
                ]
            )
            show_code, show_stdout, show_stderr = run_cli(
                [
                    "agent-runs",
                    "presets",
                    "show",
                    created.preset_id,
                    "--home",
                    str(app_home),
                ]
            )

            with closing(connect_database(database_path(app_home))) as connection:
                events = tuple(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.source == AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
                )

        self.assertEqual(create_code, 0, create_stderr)
        self.assertIn('display_name: "Local starter"', create_stdout)
        self.assertEqual(list_code, 0, list_stderr)
        self.assertIn("returned_count: 1", list_stdout)
        self.assertEqual(replace_code, 0, replace_stderr)
        self.assertEqual(stale_code, 1)
        self.assertIn("revision changed", stale_stderr)
        self.assertEqual(default_code, 0, default_stderr)
        self.assertIn("changed: yes", default_stdout)
        self.assertEqual(clear_code, 0, clear_stderr)
        self.assertIn("default: none", clear_stdout)
        self.assertEqual(delete_code, 0, delete_stderr)
        self.assertIn('status: "deleted"', delete_stdout)
        self.assertEqual(show_code, 0, show_stderr)
        self.assertIn('status: "deleted"', show_stdout)
        self.assertEqual({event.payload["command_origin"] for event in events}, {"local.cli"})

    def test_cli_help_names_the_closed_model_only_preset_family(self) -> None:
        code, stdout, stderr = run_cli(["agent-runs", "presets", "--help"])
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
