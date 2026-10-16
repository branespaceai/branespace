from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.agents.conversations.turns.context_preview as context_preview_service
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.conversations import (
    ConversationCommandError,
    append_text_message,
    create_text_message,
    preview_context_for_conversation,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.content.store import SQLiteStructuredContentStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, read_events_after
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.objects import ObjectId, StoredObject
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.support.conversations.relations import attach_extra_text_content_object
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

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
                text_character_budget=8,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=False,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertIsNone(result.database_error)
        self.assertTrue(result.found)
        self.assertEqual(result.mode, "latest")
        self.assertEqual(result.effective_message_limit, 4)
        self.assertEqual(result.effective_text_character_budget, 8)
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
            [message.text_character_count for message in result.messages], [4, 4, 4, 4]
        )
        self.assertEqual(
            [
                content.text_blocks
                for message in result.messages
                for content in message.content_objects
            ],
            [(), (), (), ()],
        )
        self.assertNotIn("zq0z", repr(result))
        self.assertNotIn("zq1z", repr(result))
        self.assertNotIn("zq2z", repr(result))
        self.assertNotIn("zq3z", repr(result))

    def test_preview_reveals_only_selected_text_when_explicitly_requested(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_four_messages(app_home)

            result = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                message_limit=4,
                text_character_budget=8,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(
            [
                content.text_blocks
                for message in result.messages
                for content in message.content_objects
            ],
            [(), (), ("zq2z",), ("zq3z",)],
        )

    def test_preview_blocks_older_text_when_newest_valid_message_exceeds_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="old",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            appended = append_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                conversation_id=created.conversation_id,
                text="newest-too-long",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

            result = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                message_limit=2,
                text_character_budget=3,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
            original_latest = SQLiteRelationStore.read_adjacency_window
            observed_limits: list[int] = []

            def recording_latest_window(*args, **kwargs):
                observed_limits.append(kwargs["limit"])
                return original_latest(*args, **kwargs)

            with patch.object(
                SQLiteRelationStore,
                "read_adjacency_window",
                autospec=True,
                side_effect=recording_latest_window,
            ):
                result = preview_context_for_conversation(
                    home=app_home,
                    conversation_id=created.conversation_id,
                    message_limit=3,
                    text_character_budget=6,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )
            with self.assertRaisesRegex(ValueError, "message_limit must be positive"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=0,
                    text_character_budget=1,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )
            with self.assertRaisesRegex(ValueError, "message_limit must not exceed 100"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=101,
                    text_character_budget=1,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )
            with self.assertRaisesRegex(ValueError, "text_character_budget must be positive"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=1,
                    text_character_budget=0,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )
            with self.assertRaisesRegex(ValueError, "text_character_budget must not exceed 200000"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=1,
                    text_character_budget=200001,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

            missing = preview_context_for_conversation(
                home=app_home,
                conversation_id="missing-conversation",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            wrong_type = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.message_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertFalse(missing.found)
        self.assertIsNone(missing.type_error)
        self.assertEqual(missing.messages, ())
        self.assertFalse(wrong_type.found)
        self.assertIsNone(wrong_type.type_error)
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            corrupt_content(
                app_home, created.content_object_id, b'{"text":"corrupt secret preview bytes"}'
            )

            result = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                message_limit=1,
                text_character_budget=100,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(result.included_count, 0)
        self.assertEqual(result.omitted_count, 1)
        self.assertEqual(result.messages[0].omission_reason, "content_unavailable")
        self.assertEqual(result.messages[0].content_objects[0].content_state, "integrity_error")
        self.assertEqual(result.messages[0].content_objects[0].text_blocks, ())
        self.assertNotIn("corrupt secret preview bytes", repr(result))
        self.assertNotIn("safe before corruption", repr(result))

    def test_preview_rejects_oversized_object_from_metadata_without_reading_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="safe before oversized replacement",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            oversized_bytes = raw_message_content_bytes("raw-sensitive-oversized-content")
            corrupt_content(app_home, created.content_object_id, oversized_bytes)

            with (
                patch.object(
                    context_preview_service,
                    "MAX_CONTEXT_CONTENT_OBJECT_BYTES",
                    len(oversized_bytes) - 1,
                ),
                patch.object(
                    context_preview_service,
                    "MAX_CONTEXT_CANDIDATE_OBJECT_BYTES",
                    len(oversized_bytes) * 2,
                ),
                patch.object(Path, "read_bytes", side_effect=AssertionError("unbounded read")),
                patch.object(MessageContentReader, "get_bounded") as bounded_read,
            ):
                result = preview_context_for_conversation(
                    home=app_home,
                    conversation_id=created.conversation_id,
                    message_limit=1,
                    text_character_budget=100,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    reveal_selected_text=True,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

        bounded_read.assert_not_called()
        self.assertEqual(result.included_count, 0)
        self.assertEqual(result.messages[0].omission_reason, "content_too_large")
        self.assertEqual(result.messages[0].content_objects[0].content_state, "too_large")
        self.assertEqual(result.messages[0].content_objects[0].text_blocks, ())
        self.assertNotIn(oversized_bytes.decode("ascii"), repr(result))

    def test_preview_accepts_multibyte_utf8_content_at_exact_decode_limits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            text = "\u00e9\U0001f642"
            content_bytes = raw_message_content_bytes(text)
            message_id, object_id = append_raw_content_message(
                app_home,
                conversation_id=created.conversation_id,
                content_bytes=content_bytes,
            )
            self.assertIn(b"\xc3\xa9", content_bytes)

            with (
                patch.object(
                    context_preview_service,
                    "MAX_CONTEXT_CONTENT_OBJECT_BYTES",
                    len(content_bytes),
                ),
                patch.object(
                    context_preview_service,
                    "MAX_CONTEXT_CANDIDATE_OBJECT_BYTES",
                    len(content_bytes),
                ),
                patch.object(
                    context_preview_service,
                    "MAX_CONTEXT_CONTENT_TEXT_CHARACTERS",
                    len(text),
                ),
            ):
                result = preview_context_for_conversation(
                    home=app_home,
                    conversation_id=created.conversation_id,
                    message_limit=1,
                    text_character_budget=len(text),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    reveal_selected_text=True,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

        self.assertEqual(result.included_count, 1)
        self.assertEqual(result.messages[0].message_id, message_id)
        self.assertEqual(result.messages[0].content_objects[0].object_id, object_id)
        self.assertEqual(result.messages[0].text_character_count, len(text))
        self.assertEqual(result.messages[0].content_objects[0].text_blocks, (text,))

    def test_preview_omits_decoded_text_over_character_cap_without_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            secret_text = "private-\u00e9-text"
            content_bytes = raw_message_content_bytes(secret_text)
            append_raw_content_message(
                app_home,
                conversation_id=created.conversation_id,
                content_bytes=content_bytes,
            )

            with (
                patch.object(
                    context_preview_service,
                    "MAX_CONTEXT_CONTENT_OBJECT_BYTES",
                    len(content_bytes),
                ),
                patch.object(
                    context_preview_service,
                    "MAX_CONTEXT_CANDIDATE_OBJECT_BYTES",
                    len(content_bytes),
                ),
                patch.object(
                    context_preview_service,
                    "MAX_CONTEXT_CONTENT_TEXT_CHARACTERS",
                    len(secret_text) - 1,
                ),
            ):
                result = preview_context_for_conversation(
                    home=app_home,
                    conversation_id=created.conversation_id,
                    message_limit=1,
                    text_character_budget=100,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    reveal_selected_text=True,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

        self.assertEqual(result.included_count, 0)
        self.assertEqual(result.messages[0].omission_reason, "content_too_large")
        content = result.messages[0].content_objects[0]
        self.assertEqual(content.content_state, "too_large")
        self.assertEqual(content.content_schema_id, "core.message.content.v1")
        self.assertEqual(content.text_blocks, ())
        self.assertNotIn(secret_text, repr(result))

    def test_preview_applies_total_object_byte_budget_newest_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="older-private-text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            appended = append_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                conversation_id=created.conversation_id,
                text="newest-text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            observed_object_ids: list[str] = []
            original_get_bounded = MessageContentReader.get_bounded

            def recording_get_bounded(store, object_id, *, max_bytes):
                observed_object_ids.append(object_id.value)
                return original_get_bounded(store, object_id, max_bytes=max_bytes)

            with (
                patch.object(
                    context_preview_service,
                    "MAX_CONTEXT_CONTENT_OBJECT_BYTES",
                    max(created.content_size_bytes, appended.content_size_bytes),
                ),
                patch.object(
                    context_preview_service,
                    "MAX_CONTEXT_CANDIDATE_OBJECT_BYTES",
                    appended.content_size_bytes,
                ),
                patch.object(MessageContentReader, "get_bounded", new=recording_get_bounded),
            ):
                result = preview_context_for_conversation(
                    home=app_home,
                    conversation_id=created.conversation_id,
                    message_limit=2,
                    text_character_budget=100,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    reveal_selected_text=True,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

        self.assertEqual(observed_object_ids, [appended.content_object_id])
        self.assertEqual(
            [message.omission_reason for message in result.messages],
            ["content_byte_budget_exceeded", None],
        )
        self.assertEqual(
            [message.content_objects[0].content_state for message in result.messages],
            ["byte_budget_exceeded", "valid"],
        )
        self.assertEqual(
            [message.content_objects[0].text_blocks for message in result.messages],
            [(), ("newest-text",)],
        )
        self.assertNotIn("older-private-text", repr(result))

    def test_preview_omits_multiple_content_objects_without_revealing_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="first text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            attach_extra_text_content_object(
                app_home,
                message_id=created.message_id,
                text="second secret text",
            )

            result = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                message_limit=1,
                text_character_budget=100,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(result.included_count, 0)
        self.assertEqual(result.omitted_count, 1)
        self.assertEqual(result.messages[0].omission_reason, "content_ambiguous")
        self.assertEqual(len(result.messages[0].content_objects), 2)
        self.assertEqual(
            [content.text_blocks for content in result.messages[0].content_objects],
            [(), ()],
        )
        self.assertNotIn("first text", repr(result))
        self.assertNotIn("second secret text", repr(result))


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def seed_four_messages(app_home: Path):
    created = create_text_message(
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        text="zq0z",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
    )
    for text in ("zq1z", "zq2z", "zq3z"):
        append_text_message(
            home=app_home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            conversation_id=created.conversation_id,
            text=text,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
        )
    return created


def raw_message_content_bytes(text: str) -> bytes:
    return json.dumps(
        {
            "schema_id": "core.message.content.v1",
            "blocks": [{"type": "text", "text": text}],
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def append_raw_content_message(
    app_home: Path,
    *,
    conversation_id: str,
    content_bytes: bytes,
) -> tuple[str, str]:
    stored_object = StoredObject(ObjectId.from_bytes(content_bytes), len(content_bytes))
    with closing(connect_database(database_path(app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        registry = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=SQLiteEventStore(connection),
            transactions=transactions,
        )
        with transactions.transaction() as scope:
            message = registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=CORE_MESSAGE_BRANE_TYPE,
                actor_id="test",
            )
            registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        role="conversation",
                        target_type=RelationTargetType.BRANE,
                        target_id=conversation_id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="message",
                        target_type=RelationTargetType.BRANE,
                        target_id=message.id,
                        position=2,
                    ),
                ),
                actor_id="test",
            )
            registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        role="message",
                        target_type=RelationTargetType.BRANE,
                        target_id=message.id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="content",
                        target_type=RelationTargetType.OBJECT,
                        target_id=stored_object.object_id.value,
                        position=2,
                    ),
                ),
                actor_id="test",
            )
            SQLiteStructuredContentStore(
                connection, transactions, require_readable=lambda: None
            ).publish(
                brane_id=message.id,
                schema_id="core.message.content.v1",
                content=content_bytes,
                scope=scope,
            )
    return message.id, stored_object.object_id.value


if __name__ == "__main__":
    unittest.main()


def corrupt_content(home, object_id, raw):
    """Simulate native corruption only in a disposable fixture."""
    with closing(connect_database(database_path(home))) as connection:
        connection.execute("DROP TRIGGER structured_content_object_no_update")
        connection.execute(
            "UPDATE structured_content_objects SET payload_text=?,size_bytes=? WHERE object_id=?",
            (raw.decode(), len(raw), object_id),
        )
        connection.commit()
