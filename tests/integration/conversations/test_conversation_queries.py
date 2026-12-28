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
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_events_after
from tests.integration.conversations.fixtures import (
    seed_sqlite_text,
    seeded_conversation,
)
from tests.support.substrate.home import sqlite_storage_provider


def _list_conversations(home: Path):
    return list_conversations(home=home, storage_provider=sqlite_storage_provider(home))


def _inspect_conversation(home: Path, conversation_id: str):
    return inspect_conversation(
        home=home, conversation_id=conversation_id, storage_provider=sqlite_storage_provider(home)
    )


def _inspect_message(home: Path, message_id: str, *, include_content: bool):
    return inspect_message(
        home=home,
        message_id=message_id,
        include_content=include_content,
        storage_provider=sqlite_storage_provider(home),
    )


def _window(home: Path, conversation_id: str, **options):
    return window_conversation_messages(
        home=home,
        conversation_id=conversation_id,
        **options,
        storage_provider=sqlite_storage_provider(home),
    )


class ConversationQueryTests(unittest.TestCase):
    def test_inspect_conversation_marks_wrong_anchor_relation_invalid(self) -> None:
        with seeded_conversation("wrong conversation anchor text") as (app_home, created):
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

            result = _inspect_conversation(app_home, created.conversation_id)

        self.assertEqual(result.message_count, 1)
        self.assertIsNone(result.messages[0].message_id)
        self.assertEqual(result.messages[0].relation_error, "conversation participant missing")
        self.assertNotIn("wrong conversation anchor text", str(result))

    def test_inspect_message_contains_malformed_content_beside_valid_relation(self) -> None:
        with seeded_conversation("valid legacy content text") as (app_home, first):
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

            result = _inspect_message(app_home, first.message_id, include_content=False)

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

    def test_window_conversation_messages_rejects_stale_adjacency_peer_content(
        self,
    ) -> None:
        with seeded_conversation("window source text") as (app_home, created):
            other = seed_sqlite_text(app_home, "other message must not leak")
            replace_relation_adjacency_peer_target(
                app_home,
                created.conversation_message_relation_id,
                anchor_target_id=created.conversation_id,
                peer_target_id=other.message_id,
            )

            result = _window(app_home, created.conversation_id, include_content=True)

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertEqual(result.returned_count, 0)
        self.assertEqual(result.messages, ())
        self.assertNotIn("other message must not leak", repr(result))

    def test_window_conversation_messages_bounds_malformed_content_relation(
        self,
    ) -> None:
        with seeded_conversation("malformed content text") as (app_home, created):
            delete_relation_participant(
                app_home,
                created.message_content_relation_id,
                role="content",
            )

            result = _window(app_home, created.conversation_id, include_content=True)

        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.messages[0].message_id, created.message_id)
        self.assertEqual(
            result.messages[0].relation_error,
            "message content relations unavailable",
        )
        self.assertEqual(result.messages[0].content_objects, ())
        self.assertNotIn("malformed content text", repr(result))

    def test_window_conversation_messages_rejects_invalid_limit_and_cursor(self) -> None:
        with seeded_conversation("invalid window cursor text") as (app_home, created):
            with self.assertRaisesRegex(ValueError, "limit must be positive."):
                _window(app_home, created.conversation_id, limit=0)
            with self.assertRaisesRegex(ValueError, "after_cursor must not be negative."):
                _window(app_home, created.conversation_id, after_cursor=-1)

    def test_reads_append_no_events(self) -> None:
        with seeded_conversation("read only text") as (app_home, created):
            before = read_events_after(database_path(app_home), after_sequence=0, limit=20)

            _list_conversations(app_home)
            _inspect_conversation(app_home, created.conversation_id)
            _inspect_message(app_home, created.message_id, include_content=True)
            _window(app_home, created.conversation_id, include_content=True)
            after = read_events_after(database_path(app_home), after_sequence=0, limit=20)

        self.assertEqual(after, before)

    def test_missing_database_returns_diagnostic_without_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = _list_conversations(app_home)

            self.assertFalse(app_home.exists())

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")

    def test_invalid_content_bytes_do_not_echo_raw_bytes(self) -> None:
        invalid_bytes = b'{"wrong_schema":"not-json-content"}'
        with seeded_conversation("old valid text") as (app_home, created):
            invalid_object = LocalObjectStore(root=app_home / "objects").put(invalid_bytes)
            from branespace.app.services.agents.conversations.messages.message_graph import (
                _record_message_graph_in_current_transaction,
            )
            from branespace.app.services.agents.conversations.messages.storage import registry_for

            provider = sqlite_storage_provider(app_home)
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

            result = _inspect_message(app_home, invalid_message.message_id, include_content=True)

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


if __name__ == "__main__":
    unittest.main()
