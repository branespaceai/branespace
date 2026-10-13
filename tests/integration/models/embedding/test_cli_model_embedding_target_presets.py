from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.app.services.models.embedding_presets import (
    get_model_embedding_target_preset,
    list_model_embedding_target_presets,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.support.substrate.home import initialized_home


class CliModelEmbeddingTargetPresetTests(unittest.TestCase):
    def test_cli_exposes_family_specific_embedding_target_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            create_code, create_stdout, create_stderr = run_cli(
                [
                    "model-embedding",
                    "presets",
                    "create",
                    *document_args(),
                    "--home",
                    str(app_home),
                ]
            )
            created = list_model_embedding_target_presets(home=app_home).presets[0]
            list_code, list_stdout, list_stderr = run_cli(
                ["model-embedding", "presets", "list", "--home", str(app_home)]
            )
            replace_code, _, replace_stderr = run_cli(
                [
                    "model-embedding",
                    "presets",
                    "replace",
                    created.preset_id,
                    "--expected-revision",
                    created.revision,
                    *document_args(
                        display_name="Updated",
                        embedding_model_id="pplx-embed-context-v1-4B",
                    ),
                    "--home",
                    str(app_home),
                ]
            )
            replaced = get_model_embedding_target_preset(
                home=app_home,
                preset_id=created.preset_id,
            )
            stale_code, _, stale_stderr = run_cli(
                [
                    "model-embedding",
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
                    "model-embedding",
                    "presets",
                    "set-default",
                    created.preset_id,
                    "--expected-revision",
                    replaced.revision,
                    "--home",
                    str(app_home),
                ]
            )
            default = list_model_embedding_target_presets(home=app_home).default
            assert default is not None
            clear_code, clear_stdout, clear_stderr = run_cli(
                [
                    "model-embedding",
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
                    "model-embedding",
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
                    "model-embedding",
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
                    if event.event_type.startswith("kernel.model.embedding_target_preset.")
                )

        self.assertEqual(create_code, 0, create_stderr)
        self.assertIn('display_name: "Local embeddings"', create_stdout)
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

    def test_cli_help_names_the_independent_embedding_target_family(self) -> None:
        code, stdout, stderr = run_cli(["model-embedding", "presets", "--help"])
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

    def test_cli_never_echoes_a_rejected_secret_shaped_argument(self) -> None:
        sentinel = "sk-private-sentinel-value"
        code, stdout, stderr = run_cli(
            [
                "model-embedding",
                "presets",
                "create",
                *document_args(),
                "--api-key",
                sentinel,
            ]
        )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertNotIn(sentinel, stderr)
        self.assertIn("unrecognized arguments for sensitive command", stderr)


def document_args(
    *,
    display_name: str = "Local embeddings",
    embedding_model_id: str = "nomic-embed-text",
) -> list[str]:
    return [
        "--display-name",
        display_name,
        "--embedding-provider-id",
        "ai.branespace.provider.ollama.embedding",
        "--embedding-provider-plugin-id",
        "ai.branespace.provider.ollama",
        "--embedding-model-id",
        embedding_model_id,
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
