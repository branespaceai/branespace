from __future__ import annotations

import io
import tempfile
import unittest
from json import loads
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.presenters.rendering_conversations import print_text_message_creation_result
from branespace.app.services.agents.conversations import TextMessageCreationResult
from tests.support.substrate.cli import (
    LocalCliTestCase,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class BranespaceCliTests(LocalCliTestCase):
    def test_conversations_window_pages_without_content_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "first cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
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
                    "second cli message",
                ]
            )
            self.assertEqual(append_code, 0, append_stdout + append_stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "window",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--limit",
                    "1",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["returned_count"], 1)
        self.assertTrue(payload["has_more"])
        self.assertNotIn("first cli message", stdout)
        self.assertNotIn("second cli message", stdout)

    def test_conversations_create_text_message_rejects_empty_text_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("message content is invalid.", stderr)
            self.assertNotIn("block text", stderr)
            self.assertFalse(app_home.exists())

    def test_conversations_create_text_message_parse_errors_do_not_echo_text(
        self,
    ) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "create-text-message",
                "--text",
                "do not echo this message",
                "--unexpected",
                "do not echo this argument",
            ]
        )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("unrecognized arguments for sensitive command", stderr)
        self.assertNotIn("do not echo this message", stderr)
        self.assertNotIn("do not echo this argument", stderr)

    def test_conversations_list_reports_metadata_without_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli list hidden text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)

            code, stdout, stderr = self.run_cli(["conversations", "list", "--home", str(app_home)])

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["returned_count"], 1)
        self.assertEqual(payload["conversations"][0]["brane_type"], "core.conversation")
        self.assertNotIn("cli list hidden text", stdout)

    def test_conversations_list_limit_parse_errors_do_not_echo_values(self) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "list",
                "--limit",
                "do-not-echo-limit",
            ]
        )

        self.assertEqual(stdout, "")
        self.assertNotIn("do-not-echo-limit", stderr)
        self.assertEqual(code, 1)
        self.assertIn("limit must be an integer.", stderr)

    def test_conversations_inspect_reports_message_link_without_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli inspect hidden text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "inspect",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertTrue(payload["found"])
        self.assertEqual(payload["conversation_id"], created["conversation_id"])
        self.assertEqual(payload["messages"][0]["message_id"], created["message_id"])
        self.assertNotIn("cli inspect hidden text", stdout)

    def test_conversations_message_inspect_requires_explicit_content_reveal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli reveal text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            metadata_code, metadata_stdout, metadata_stderr = self.run_cli(
                [
                    "conversations",
                    "messages",
                    "inspect",
                    created["message_id"],
                    "--home",
                    str(app_home),
                ]
            )
            reveal_code, reveal_stdout, reveal_stderr = self.run_cli(
                [
                    "conversations",
                    "messages",
                    "inspect",
                    created["message_id"],
                    "--home",
                    str(app_home),
                    "--include-content",
                ]
            )

        self.assertEqual(metadata_code, 0, metadata_stdout + metadata_stderr)
        self.assertEqual(metadata_stderr, "")
        self.assertNotIn("cli reveal text", metadata_stdout)
        metadata = loads(metadata_stdout)
        self.assertEqual(metadata["content_objects"][0]["content_state"], "available")
        self.assertEqual(metadata["content_objects"][0]["text_blocks"], [])

        self.assertEqual(reveal_code, 0, reveal_stdout + reveal_stderr)
        self.assertEqual(reveal_stderr, "")
        reveal = loads(reveal_stdout)
        self.assertEqual(reveal["content_objects"][0]["content_state"], "valid")
        self.assertEqual(reveal["content_objects"][0]["text_blocks"], ["cli reveal text"])

    def test_conversations_message_inspect_parse_errors_do_not_echo_values(self) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "messages",
                "inspect",
                "do-not-echo-message-id",
                "--include-content",
                "--unexpected",
                "do-not-echo-argument",
            ]
        )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("unrecognized arguments for sensitive command", stderr)
        self.assertNotIn("do-not-echo-message-id", stderr)
        self.assertNotIn("do-not-echo-argument", stderr)

    def test_conversations_print_text_message_creation_result_omits_text(self) -> None:
        result = TextMessageCreationResult(
            app_home=Path("/tmp/branespace-test-home"),
            command_name="kernel.conversations.create_text_message",
            command_origin="local.cli",
            content_schema_id="core.message.content.v1",
            conversation_id="11111111-1111-4111-8111-111111111111",
            message_id="22222222-2222-4222-8222-222222222222",
            content_object_id="a" * 64,
            content_size_bytes=91,
            conversation_message_relation_id="33333333-3333-4333-8333-333333333333",
            message_content_relation_id="44444444-4444-4444-8444-444444444444",
        )
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            print_text_message_creation_result(result)

        output = stdout.getvalue()
        payload = loads(output)
        self.assertEqual(payload["content_schema_id"], "core.message.content.v1")
        self.assertEqual(payload["content_object_id"], "a" * 64)
        self.assertEqual(payload["app_home"], "/tmp/branespace-test-home")
        self.assertNotIn("text:", output)


if __name__ == "__main__":
    unittest.main()
