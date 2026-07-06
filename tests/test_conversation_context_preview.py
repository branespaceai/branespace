from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.conversations.context_preview as context_preview_service
from branespace.app.services.conversations import (
    ConversationCommandError,
    append_text_message,
    create_text_message,
    preview_context_for_conversation,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path, initialize_database
from branespace.data_layer.sqlite.events.store import read_events_after
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOTS = (PROJECT_ROOT / "plugins",)


class ConversationContextPreviewTests(unittest.TestCase):
    def test_preview_selects_newest_whole_messages_and_hides_text_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_four_messages(app_home)

            result = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                message_limit=4,
                text_character_budget=4,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=False,
            )

        self.assertIsNone(result.database_error)
        self.assertTrue(result.found)
        self.assertEqual(result.mode, "latest")
        self.assertEqual(result.effective_message_limit, 4)
        self.assertEqual(result.effective_text_character_budget, 4)
        self.assertEqual(result.fetched_count, 4)
        self.assertEqual(result.candidate_count, 4)
        self.assertEqual(result.included_count, 2)
        self.assertEqual(result.omitted_count, 2)
        self.assertTrue(result.has_older is False)
        self.assertEqual(
            [message.included for message in result.messages], [False, False, True, True]
        )
        self.assertEqual(
            [message.omission_reason for message in result.messages],
            ["text_budget_exceeded", "text_budget_exceeded", None, None],
        )
        self.assertEqual(
            [message.text_character_count for message in result.messages], [2, 2, 2, 2]
        )
        self.assertEqual(
            [
                content.text_blocks
                for message in result.messages
                for content in message.content_objects
            ],
            [(), (), (), ()],
        )
        self.assertNotIn("m0", repr(result))
        self.assertNotIn("m1", repr(result))
        self.assertNotIn("m2", repr(result))
        self.assertNotIn("m3", repr(result))

    def test_preview_reveals_only_selected_text_when_explicitly_requested(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_four_messages(app_home)

            result = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                message_limit=4,
                text_character_budget=4,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=True,
            )

        self.assertEqual(
            [
                content.text_blocks
                for message in result.messages
                for content in message.content_objects
            ],
            [(), (), ("m2",), ("m3",)],
        )

    def test_preview_blocks_older_text_when_newest_valid_message_exceeds_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="old",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            appended = append_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                conversation_id=created.conversation_id,
                text="newest-too-long",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                message_limit=2,
                text_character_budget=3,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=True,
            )

        self.assertEqual(result.included_count, 0)
        self.assertEqual(result.omitted_count, 2)
        self.assertEqual(
            [message.message_id for message in result.messages],
            [created.message_id, appended.message_id],
        )
        self.assertEqual(
            [message.omission_reason for message in result.messages],
            ["text_budget_exceeded", "text_budget_exceeded"],
        )
        self.assertEqual(
            [
                content.text_blocks
                for message in result.messages
                for content in message.content_objects
            ],
            [(), ()],
        )
        self.assertIsNone(result.oldest_cursor)
        self.assertIsNone(result.newest_cursor)

    def test_preview_uses_bounded_latest_adjacency_read_and_remains_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_four_messages(app_home)
            before_events = read_events_after(database_path(app_home), after_sequence=0, limit=100)
            original_latest = context_preview_service.read_relation_adjacency_latest_window
            observed_limits: list[int] = []

            def recording_latest_window(*args, **kwargs):
                observed_limits.append(kwargs["limit"])
                return original_latest(*args, **kwargs)

            with patch.object(
                context_preview_service,
                "read_relation_adjacency_latest_window",
                side_effect=recording_latest_window,
            ):
                result = preview_context_for_conversation(
                    home=app_home,
                    conversation_id=created.conversation_id,
                    message_limit=3,
                    text_character_budget=6,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            after_events = read_events_after(database_path(app_home), after_sequence=0, limit=100)

        self.assertEqual(observed_limits, [4])
        self.assertEqual(result.fetched_count, 4)
        self.assertEqual(result.candidate_count, 3)
        self.assertEqual(before_events, after_events)

    def test_preview_rejects_invalid_origin_and_limits_without_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(ConversationCommandError, "not allowed"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=1,
                    text_character_budget=1,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                )
            with self.assertRaisesRegex(ValueError, "message_limit must be positive"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=0,
                    text_character_budget=1,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            with self.assertRaisesRegex(ValueError, "message_limit must not exceed 100"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=101,
                    text_character_budget=1,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            with self.assertRaisesRegex(ValueError, "text_character_budget must be positive"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=1,
                    text_character_budget=0,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            with self.assertRaisesRegex(ValueError, "text_character_budget must not exceed 200000"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=1,
                    text_character_budget=200001,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

        self.assertFalse(app_home.exists())

    def test_preview_reports_missing_and_wrong_type_conversations_without_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="message brane text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            missing = preview_context_for_conversation(
                home=app_home,
                conversation_id="missing-conversation",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            wrong_type = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.message_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

        self.assertFalse(missing.found)
        self.assertIsNone(missing.type_error)
        self.assertEqual(missing.messages, ())
        self.assertTrue(wrong_type.found)
        self.assertEqual(wrong_type.type_error, "expected core.conversation")
        self.assertEqual(wrong_type.messages, ())
        self.assertNotIn("message brane text", repr(wrong_type))

    def test_preview_omits_corrupt_content_without_echoing_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="safe before corruption",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            object_path = (
                app_home
                / "objects"
                / "sha256"
                / created.content_object_id[:2]
                / created.content_object_id
            )
            object_path.write_bytes(b"corrupt secret preview bytes")

            result = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                message_limit=1,
                text_character_budget=100,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=True,
            )

        self.assertEqual(result.included_count, 0)
        self.assertEqual(result.omitted_count, 1)
        self.assertEqual(result.messages[0].omission_reason, "content_unavailable")
        self.assertEqual(result.messages[0].content_objects[0].content_state, "integrity_error")
        self.assertEqual(result.messages[0].content_objects[0].text_blocks, ())
        self.assertNotIn("corrupt secret preview bytes", repr(result))
        self.assertNotIn("safe before corruption", repr(result))


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_database(app_home)
    return app_home


def seed_four_messages(app_home: Path):
    created = create_text_message(
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        text="m0",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    for text in ("m1", "m2", "m3"):
        append_text_message(
            home=app_home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            conversation_id=created.conversation_id,
            text=text,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    return created


if __name__ == "__main__":
    unittest.main()
