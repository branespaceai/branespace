from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.conversations import (
    inspect_conversation,
    inspect_message,
    list_conversations,
    window_conversation_messages,
)
from branespace.app.services.agents.conversations.messages.commands import create_text_message
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_events_after
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.integration.conversations.fixtures import (
    append_sqlite_text,
    initialized_home,
    seed_sqlite_text,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PLUGIN_SOURCE_ROOTS = (PROJECT_ROOT / "plugins",)


class ConversationQueryTests(unittest.TestCase):
    def test_list_conversations_returns_metadata_without_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="list query secret text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

            result = list_conversations(
                home=app_home,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertIsNone(result.database_error)
        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.conversations[0].conversation_id, created.conversation_id)
        self.assertEqual(result.conversations[0].brane_type, "core.conversation")
        self.assertNotIn("list query secret text", str(result))

    def test_inspect_conversation_returns_membership_relation_and_message_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "conversation inspect text")

            result = inspect_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertIsNone(result.database_error)
        self.assertTrue(result.found)
        self.assertIsNone(result.type_error)
        self.assertEqual(result.conversation_id, created.conversation_id)
        self.assertEqual(result.message_count, 1)
        self.assertEqual(result.messages[0].message_id, created.message_id)
        self.assertEqual(
            result.messages[0].relation_id,
            created.conversation_message_relation_id,
        )
        self.assertNotIn("conversation inspect text", str(result))

    def test_inspect_conversation_marks_wrong_anchor_relation_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "wrong conversation anchor text")
            other = seed_sqlite_text(app_home, "other conversation anchor text")
            replace_relation_participant_target(
                app_home,
                created.conversation_message_relation_id,
                role="conversation",
                target_type="brane",
                target_id=other.conversation_id,
            )
            replace_relation_participant_target(
                app_home,
                created.conversation_message_relation_id,
                role="message",
                target_type="brane",
                target_id=created.conversation_id,
            )

            result = inspect_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(result.message_count, 1)
        self.assertIsNone(result.messages[0].message_id)
        self.assertEqual(result.messages[0].relation_error, "conversation participant missing")
        self.assertNotIn("wrong conversation anchor text", str(result))

    def test_inspect_conversation_contains_malformed_membership_beside_valid_relation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            first = seed_sqlite_text(app_home, "malformed legacy membership text")
            second = append_sqlite_text(
                app_home, first.conversation_id, "valid legacy membership text"
            )
            delete_relation_participant(
                app_home,
                first.conversation_message_relation_id,
                role="message",
            )

            result = inspect_conversation(
                home=app_home,
                conversation_id=first.conversation_id,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        messages_by_relation = {message.relation_id: message for message in result.messages}
        self.assertIsNone(result.database_error)
        self.assertEqual(result.message_count, 2)
        self.assertIsNone(messages_by_relation[first.conversation_message_relation_id].message_id)
        self.assertEqual(
            messages_by_relation[first.conversation_message_relation_id].relation_error,
            "relation invalid",
        )
        self.assertEqual(
            messages_by_relation[second.conversation_message_relation_id].message_id,
            second.message_id,
        )
        self.assertIsNone(
            messages_by_relation[second.conversation_message_relation_id].relation_error
        )

    def test_inspect_message_metadata_does_not_decode_or_echo_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "metadata should not echo")

            result = inspect_message(
                home=app_home,
                message_id=created.message_id,
                include_content=False,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertIsNone(result.database_error)
        self.assertTrue(result.found)
        self.assertFalse(result.include_content)
        self.assertEqual(result.content_object_count, 1)
        content = result.content_objects[0]
        self.assertEqual(content.object_id, created.content_object_id)
        self.assertEqual(content.content_state, "available")
        self.assertIsNone(content.content_schema_id)
        self.assertEqual(content.text_blocks, ())
        self.assertNotIn("metadata should not echo", str(result))

    def test_inspect_message_with_content_reveals_valid_text_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "explicit reveal text")

            result = inspect_message(
                home=app_home,
                message_id=created.message_id,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertTrue(result.include_content)
        content = result.content_objects[0]
        self.assertEqual(content.content_state, "valid")
        self.assertEqual(content.content_schema_id, "core.message.content.v1")
        self.assertEqual(content.text_blocks, ("explicit reveal text",))

    def test_inspect_message_contains_malformed_content_beside_valid_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            first = seed_sqlite_text(app_home, "valid legacy content text")
            malformed = seed_sqlite_text(app_home, "malformed legacy content text")
            replace_relation_participant_target(
                app_home,
                malformed.message_content_relation_id,
                role="message",
                target_type="brane",
                target_id=first.message_id,
            )
            delete_relation_participant(
                app_home,
                malformed.message_content_relation_id,
                role="content",
            )

            result = inspect_message(
                home=app_home,
                message_id=first.message_id,
                include_content=False,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        content_by_relation = {content.relation_id: content for content in result.content_objects}
        self.assertIsNone(result.database_error)
        self.assertEqual(result.content_object_count, 2)
        self.assertEqual(
            content_by_relation[first.message_content_relation_id].content_state,
            "available",
        )
        invalid = content_by_relation[malformed.message_content_relation_id]
        self.assertEqual(invalid.content_state, "relation_invalid")
        self.assertEqual(invalid.content_error, "relation invalid")
        self.assertIsNone(invalid.object_id)
        self.assertEqual(invalid.text_blocks, ())

    def test_window_conversation_messages_pages_by_strict_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            first = seed_sqlite_text(app_home, "first window text")
            second = append_sqlite_text(app_home, first.conversation_id, "second window text")
            third = append_sqlite_text(app_home, first.conversation_id, "third window text")

            first_page = window_conversation_messages(
                home=app_home,
                conversation_id=first.conversation_id,
                limit=2,
                after_cursor=None,
                include_content=False,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            second_page = window_conversation_messages(
                home=app_home,
                conversation_id=first.conversation_id,
                limit=2,
                after_cursor=first_page.next_cursor,
                include_content=False,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(
            [message.message_id for message in first_page.messages],
            [first.message_id, second.message_id],
        )
        self.assertTrue(first_page.has_more)
        self.assertEqual(
            [message.message_id for message in second_page.messages],
            [third.message_id],
        )
        self.assertFalse(second_page.has_more)
        self.assertNotIn("first window text", repr(first_page))
        self.assertNotIn("second window text", repr(first_page))
        self.assertNotIn("third window text", repr(second_page))

    def test_window_conversation_messages_handles_long_conversation_bounded_page(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "message 0")
            for message_number in range(1, 150):
                append_sqlite_text(app_home, created.conversation_id, f"message {message_number}")

            result = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=25,
                include_content=False,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(result.returned_count, 25)
        self.assertTrue(result.has_more)
        self.assertNotIn("message 149", repr(result))

    def test_window_conversation_messages_reveals_content_only_when_requested(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "explicit window reveal text")

            metadata_only = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                include_content=False,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            with_content = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(metadata_only.messages[0].content_objects[0].text_blocks, ())
        self.assertEqual(
            with_content.messages[0].content_objects[0].text_blocks,
            ("explicit window reveal text",),
        )

    def test_window_conversation_messages_rejects_stale_adjacency_peer_content(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "window source text")
            other = seed_sqlite_text(app_home, "other message must not leak")
            replace_relation_adjacency_peer_target(
                app_home,
                created.conversation_message_relation_id,
                anchor_target_id=created.conversation_id,
                peer_target_id=other.message_id,
            )

            result = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertEqual(result.returned_count, 0)
        self.assertEqual(result.messages, ())
        self.assertNotIn("other message must not leak", repr(result))

    def test_window_conversation_messages_bounds_malformed_membership_relation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "malformed membership text")
            delete_relation_participant(
                app_home,
                created.conversation_message_relation_id,
                role="message",
            )

            result = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertEqual(result.returned_count, 0)
        self.assertEqual(result.messages, ())
        self.assertNotIn("malformed membership text", repr(result))

    def test_window_conversation_messages_bounds_malformed_content_relation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "malformed content text")
            delete_relation_participant(
                app_home,
                created.message_content_relation_id,
                role="content",
            )

            result = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.messages[0].message_id, created.message_id)
        self.assertEqual(
            result.messages[0].relation_error,
            "message content relations unavailable",
        )
        self.assertEqual(result.messages[0].content_objects, ())
        self.assertNotIn("malformed content text", repr(result))

    def test_window_conversation_messages_rejects_invalid_limit_and_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "invalid window cursor text")

            with self.assertRaisesRegex(ValueError, "limit must be positive."):
                window_conversation_messages(
                    home=app_home,
                    conversation_id=created.conversation_id,
                    limit=0,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )
            with self.assertRaisesRegex(ValueError, "after_cursor must not be negative."):
                window_conversation_messages(
                    home=app_home,
                    conversation_id=created.conversation_id,
                    after_cursor=-1,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

    def test_inspect_message_does_not_reveal_content_for_wrong_anchor_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "wrong message anchor text")
            replace_relation_participant_target(
                app_home,
                created.message_content_relation_id,
                role="message",
                target_type="brane",
                target_id=created.conversation_id,
            )
            add_relation_participant(
                app_home,
                created.message_content_relation_id,
                position=3,
                role="not_message",
                target_type="brane",
                target_id=created.message_id,
            )

            result = inspect_message(
                home=app_home,
                message_id=created.message_id,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(result.content_object_count, 0)
        self.assertEqual(result.content_objects, ())
        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertNotIn("wrong message anchor text", str(result))

    def test_reads_append_no_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "read only text")
            before = read_events_after(database_path(app_home), after_sequence=0, limit=20)

            list_conversations(
                home=app_home,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            inspect_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            inspect_message(
                home=app_home,
                message_id=created.message_id,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            after = read_events_after(database_path(app_home), after_sequence=0, limit=20)

        self.assertEqual(after, before)

    def test_missing_database_returns_diagnostic_without_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = list_conversations(
                home=app_home,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

            self.assertFalse(app_home.exists())

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")

    def test_missing_content_object_reports_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "missing object text")

            # An identical legacy file cannot repair a missing database reference.
            from branespace.kernel.domain.substrate.message_content import (
                message_content_bytes_from_text,
            )

            LocalObjectStore(root=app_home / "objects").put(
                message_content_bytes_from_text("missing object text")
            )
            provider = SQLiteConversationStorageProvider(database_path(app_home))
            with provider.session() as session, session.transaction() as scope:
                session.structured_content.remove_references(
                    brane_id=created.message_id, scope=scope
                )

            result = inspect_message(
                home=app_home,
                message_id=created.message_id,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        content = result.content_objects[0]
        self.assertEqual(content.content_state, "unavailable")
        self.assertEqual(content.object_id, created.content_object_id)
        self.assertEqual(content.text_blocks, ())
        self.assertNotIn("missing object text", str(result))

    def test_invalid_content_bytes_do_not_echo_raw_bytes(self) -> None:
        invalid_bytes = b'{"wrong_schema":"not-json-content"}'
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_sqlite_text(app_home, "old valid text")
            invalid_object = LocalObjectStore(root=app_home / "objects").put(invalid_bytes)
            from branespace.app.services.agents.conversations.messages.message_graph import (
                _record_message_graph_in_current_transaction,
            )
            from branespace.app.services.agents.conversations.messages.storage import registry_for

            provider = SQLiteConversationStorageProvider(database_path(app_home))
            with provider.session() as session, session.transaction() as scope:
                invalid_message = _record_message_graph_in_current_transaction(
                    registry=registry_for(session),
                    scope=scope,
                    conversation_id=created.conversation_id,
                    content_object_id=invalid_object.object_id.value,
                    content_size_bytes=invalid_object.size_bytes,
                    actor_id=None,
                )
                session.structured_content.publish(
                    brane_id=invalid_message.message_id,
                    schema_id="core.message.content.v1",
                    content=invalid_bytes,
                    scope=scope,
                )

            result = inspect_message(
                home=app_home,
                message_id=invalid_message.message_id,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        content = result.content_objects[0]
        self.assertEqual(content.content_state, "invalid")
        self.assertEqual(content.text_blocks, ())
        self.assertNotIn("not-json-content", str(result))
        self.assertNotIn("old valid text", str(result))


def replace_relation_participant_target(
    app_home: Path,
    relation_id: str,
    *,
    role: str,
    target_type: str,
    target_id: str,
) -> None:
    with closing(sqlite3.connect(database_path(app_home))) as connection:
        connection.execute(
            """
            UPDATE relation_participants
            SET target_type = ?,
                target_id = ?
            WHERE relation_id = ?
                AND role = ?
            """,
            (target_type, target_id, relation_id, role),
        )
        connection.commit()


def delete_relation_participant(
    app_home: Path,
    relation_id: str,
    *,
    role: str,
) -> None:
    with closing(sqlite3.connect(database_path(app_home))) as connection:
        connection.execute(
            """
            DELETE FROM relation_participants
            WHERE relation_id = ?
                AND role = ?
            """,
            (relation_id, role),
        )
        connection.commit()


def replace_relation_adjacency_peer_target(
    app_home: Path,
    relation_id: str,
    *,
    anchor_target_id: str,
    peer_target_id: str,
) -> None:
    with closing(sqlite3.connect(database_path(app_home))) as connection:
        connection.execute(
            """
            UPDATE relation_adjacency
            SET peer_target_id = ?
            WHERE relation_id = ?
                AND anchor_target_type = 'brane'
                AND anchor_target_id = ?
                AND relation_type = 'core.conversation.has_message'
                AND peer_role = 'message'
                AND peer_target_type = 'brane'
            """,
            (peer_target_id, relation_id, anchor_target_id),
        )
        connection.commit()


def add_relation_participant(
    app_home: Path,
    relation_id: str,
    *,
    position: int,
    role: str,
    target_type: str,
    target_id: str,
) -> None:
    with closing(sqlite3.connect(database_path(app_home))) as connection:
        connection.execute(
            """
            INSERT INTO relation_participants (
                relation_id,
                position,
                role,
                target_type,
                target_id
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (relation_id, position, role, target_type, target_id),
        )
        connection.commit()


if __name__ == "__main__":
    unittest.main()
