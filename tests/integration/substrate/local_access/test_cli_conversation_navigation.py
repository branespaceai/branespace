from __future__ import annotations

import tempfile
import unittest
from json import loads
from pathlib import Path
from unittest.mock import patch

from tests.support.substrate.cli import (
    LocalCliTestCase,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class BranespaceCliTests(LocalCliTestCase):
    def test_conversations_help_describes_trusted_local_graph_inspect_and_create(self) -> None:
        code, stdout, stderr = self.run_cli(["conversations", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Inspect and create trusted local conversation graph entries.", stdout)
        self.assertIn("list", stdout)
        self.assertIn("inspect", stdout)
        self.assertIn("create-text-message", stdout)
        self.assertIn("append-capability-result-message", stdout)
        self.assertIn("model-turn", stdout)

    def test_conversations_main_help_describes_ensure_inspect_and_window(self) -> None:
        code, stdout, stderr = self.run_cli(["conversations", "main", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("ensure", stdout)
        self.assertIn("inspect", stdout)
        self.assertIn("window", stdout)

    def test_conversations_context_help_describes_preview(self) -> None:
        code, stdout, stderr = self.run_cli(["conversations", "context", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("preview", stdout)

    def test_conversations_context_preview_returns_metadata_without_text_by_default(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "m0",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            for text in ("m1", "m2", "m3"):
                append_code, append_stdout, append_stderr = self.run_cli(
                    [
                        "conversations",
                        "append-text-message",
                        created["conversation_id"],
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                        "--text",
                        text,
                    ]
                )
                self.assertEqual(append_code, 0, append_stdout + append_stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context",
                    "preview",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--message-limit",
                    "4",
                    "--text-character-budget",
                    "4",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["command_name"], "kernel.conversations.context.preview")
        self.assertEqual(payload["conversation_id"], created["conversation_id"])
        self.assertEqual(payload["included_count"], 2)
        self.assertEqual(payload["omitted_count"], 2)
        self.assertEqual(
            [message["included"] for message in payload["messages"]],
            [False, False, True, True],
        )
        text_blocks = [
            text
            for message in payload["messages"]
            for content in message["content_objects"]
            for text in content["text_blocks"]
        ]
        self.assertEqual(text_blocks, [])

    def test_conversations_context_preview_reveals_selected_text_only_when_requested(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "m0",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            for text in ("m1", "m2", "m3"):
                append_code, append_stdout, append_stderr = self.run_cli(
                    [
                        "conversations",
                        "append-text-message",
                        created["conversation_id"],
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                        "--text",
                        text,
                    ]
                )
                self.assertEqual(append_code, 0, append_stdout + append_stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context",
                    "preview",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--message-limit",
                    "4",
                    "--text-character-budget",
                    "4",
                    "--reveal-selected-text",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(
            [
                content["text_blocks"]
                for message in payload["messages"]
                for content in message["content_objects"]
            ],
            [[], [], ["m2"], ["m3"]],
        )

    def test_conversations_context_preview_rejects_invalid_budget_without_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context",
                    "preview",
                    "missing",
                    "--home",
                    str(app_home),
                    "--text-character-budget",
                    "0",
                ]
            )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertFalse(app_home.exists())
        self.assertIn("text-character-budget must be greater than zero.", stderr)
        self.assertNotIn(str(app_home), stderr)

    def test_conversations_main_ensure_creates_and_reuses_main(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            created_code, created_stdout, created_stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "ensure",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )
            reused_code, reused_stdout, reused_stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "ensure",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )

        self.assertEqual(created_code, 0, created_stdout + created_stderr)
        self.assertEqual(reused_code, 0, reused_stdout + reused_stderr)
        created_payload = loads(created_stdout)
        reused_payload = loads(reused_stdout)
        self.assertEqual(created_payload["state"], "created")
        self.assertEqual(reused_payload["state"], "found")
        self.assertEqual(created_payload["conversation_id"], reused_payload["conversation_id"])
        self.assertEqual(
            created_payload["relation_type"],
            "core.conversations.local_main_conversation",
        )

    def test_conversations_main_window_latest_and_older_before(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            ensured_code, ensured_stdout, ensured_stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "ensure",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )
            self.assertEqual(ensured_code, 0, ensured_stdout + ensured_stderr)
            conversation_id = loads(ensured_stdout)["conversation_id"]
            for index in range(4):
                append_code, append_stdout, append_stderr = self.run_cli(
                    [
                        "conversations",
                        "append-text-message",
                        conversation_id,
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                        "--text",
                        f"message {index}",
                    ]
                )
                self.assertEqual(append_code, 0, append_stdout + append_stderr)

            latest_code, latest_stdout, latest_stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "window",
                    "--mode",
                    "latest",
                    "--limit",
                    "2",
                    "--include-content",
                    "--home",
                    str(app_home),
                ]
            )
            latest_payload = loads(latest_stdout)
            older_code, older_stdout, older_stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "window",
                    "--mode",
                    "older-before",
                    "--before-cursor",
                    str(latest_payload["oldest_cursor"]),
                    "--limit",
                    "2",
                    "--include-content",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(latest_code, 0, latest_stdout + latest_stderr)
        self.assertEqual(older_code, 0, older_stdout + older_stderr)
        older_payload = loads(older_stdout)
        self.assertEqual(latest_payload["mode"], "latest")
        self.assertIsNone(latest_payload["before_cursor"])
        self.assertEqual(older_payload["mode"], "older_before")
        self.assertEqual(older_payload["before_cursor"], latest_payload["oldest_cursor"])
        self.assertLess(older_payload["newest_cursor"], latest_payload["oldest_cursor"])
        self.assertEqual(latest_payload["returned_count"], 2)
        self.assertEqual(older_payload["returned_count"], 2)
        self.assertEqual(
            [
                content["text_blocks"][0]
                for message in latest_payload["messages"]
                for content in message["content_objects"]
            ],
            ["message 2", "message 3"],
        )
        self.assertEqual(
            [
                content["text_blocks"][0]
                for message in older_payload["messages"]
                for content in message["content_objects"]
            ],
            ["message 0", "message 1"],
        )
        self.assertTrue(latest_payload["has_older"])
        self.assertFalse(older_payload["has_older"])

    def test_conversations_main_window_rejects_invalid_older_before_cursor_without_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "window",
                    "--mode",
                    "older-before",
                    "--before-cursor",
                    "0",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertFalse(app_home.exists())
        self.assertNotIn(str(app_home), stderr)

    def test_conversations_main_window_rejects_invalid_mode_without_echoing_value_or_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            bad_mode = f"{app_home}/older-before"

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "window",
                    "--mode",
                    bad_mode,
                    "--home",
                    str(app_home),
                ]
            )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertFalse(app_home.exists())
        self.assertNotIn(str(app_home), stderr)
        self.assertNotIn(bad_mode, stderr)

    def test_conversations_main_window_rejects_large_limit_without_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with patch(
                "branespace.app.cli.main.conversation_commands.services.read_local_main_conversation_latest_window",
                side_effect=ValueError("limit must not exceed 100."),
            ) as read_latest_window:
                code, stdout, stderr = self.run_cli(
                    [
                        "conversations",
                        "main",
                        "window",
                        "--limit",
                        "101",
                        "--home",
                        str(app_home),
                    ]
                )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertFalse(app_home.exists())
        self.assertNotIn(str(app_home), stderr)
        self.assertIn("limit must not exceed 100.", stderr)
        read_latest_window.assert_not_called()


if __name__ == "__main__":
    unittest.main()
