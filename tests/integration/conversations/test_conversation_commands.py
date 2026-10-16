from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.conversations import (
    ConversationCommandError,
    append_text_message,
    create_text_message,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.agents.conversations.messages.message_graph import (
    record_message_model_invocation_relation,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import read_branes
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, read_events_after
from branespace.data_layer.sqlite.substrate.relations.store import read_relations_for_target
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PLUGIN_SOURCE_ROOTS = (PROJECT_ROOT / "plugins",)
CANONICAL_HELLO_BYTES = (
    b'{"blocks":[{"text":"Hello graph","type":"text"}],"schema_id":"core.message.content.v1"}'
)


class ConversationCommandTests(unittest.TestCase):
    def test_record_message_model_invocation_relation_links_message_to_terminal_event(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="Input message",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            terminal_event = append_fixture_event(
                app_home,
                "kernel.model.invocation.completed",
            )

            relation_id = record_message_model_invocation_relation(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                app_home=app_home,
                message_id=created.message_id,
                terminal_event_id=terminal_event.id,
                relation_type=CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
                actor_id="ai.branespace.core.local_model_caller",
            )

            message_relations = read_relations_for_target(
                database_path(app_home),
                target_type="brane",
                target_id=created.message_id,
                limit=10,
            )

        self.assertIn(relation_id, {relation.id for relation in message_relations})

    def test_append_text_message_adds_message_to_existing_conversation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="First message",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            appended = append_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                conversation_id=created.conversation_id,
                text="Second message",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

            branes = read_branes(database_path(app_home), limit=10)
            conversation_relations = read_relations_for_target(
                database_path(app_home),
                target_type="brane",
                target_id=created.conversation_id,
                limit=10,
            )

        self.assertEqual(
            appended.command_name,
            "kernel.conversations.append_text_message",
        )
        self.assertEqual(appended.conversation_id, created.conversation_id)
        self.assertNotEqual(appended.message_id, created.message_id)
        self.assertEqual(
            [brane.brane_type for brane in branes].count("core.conversation"),
            1,
        )
        self.assertEqual(
            [
                relation.relation_type
                for relation in conversation_relations
                if relation.relation_type == "core.conversation.has_message"
            ],
            [
                "core.conversation.has_message",
                "core.conversation.has_message",
            ],
        )
        self.assertNotIn("Second message", str(appended))

    def test_append_text_message_rejects_missing_conversation_before_object_write(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "Conversation graph could not be recorded.",
            ):
                append_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    conversation_id="missing-conversation",
                    text="must not be stored",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

            object_file_count = len(
                [path for path in (app_home / "objects").rglob("*") if path.is_file()]
            )

        self.assertEqual(object_file_count, 0)

    def test_append_text_message_rejects_wrong_brane_type_before_object_write(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="Original message",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

            with self.assertRaisesRegex(
                ConversationCommandError,
                "Conversation graph could not be recorded.",
            ):
                append_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    conversation_id=created.message_id,
                    text="must not be stored",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

            object_file_count = len(
                [path for path in (app_home / "objects").rglob("*") if path.is_file()]
            )

        self.assertEqual(object_file_count, 0)

    def test_create_text_message_writes_content_object_and_generic_graph_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            before_sequence = read_events_after(
                database_path(app_home), after_sequence=0, limit=100
            )[-1].sequence

            result = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="Hello graph",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

            content_bytes = read_content(app_home, result)
            self.assertFalse(any(p.is_file() for p in (app_home / "objects").rglob("*")))
            branes = read_branes(database_path(app_home), limit=10)
            conversation_relations = read_relations_for_target(
                database_path(app_home),
                target_type="brane",
                target_id=result.conversation_id,
                limit=10,
            )
            message_relations = read_relations_for_target(
                database_path(app_home),
                target_type="brane",
                target_id=result.message_id,
                limit=10,
            )
            object_relations = read_relations_for_target(
                database_path(app_home),
                target_type="object",
                target_id=result.content_object_id,
                limit=10,
            )
            events = read_events_after(
                database_path(app_home), after_sequence=before_sequence, limit=100
            )

        self.assertEqual(result.command_name, "kernel.conversations.create_text_message")
        self.assertEqual(result.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(result.content_schema_id, "core.message.content.v1")
        self.assertEqual(result.content_size_bytes, len(CANONICAL_HELLO_BYTES))
        self.assertEqual(content_bytes, CANONICAL_HELLO_BYTES)
        branes_by_id = {
            brane.id: brane
            for brane in branes
            if brane.brane_type in ("core.conversation", "core.message")
        }
        self.assertEqual(set(branes_by_id), {result.conversation_id, result.message_id})
        self.assertEqual(branes_by_id[result.conversation_id].brane_type, "core.conversation")
        self.assertEqual(branes_by_id[result.message_id].brane_type, "core.message")
        self.assertEqual(
            sorted(relation.relation_type for relation in conversation_relations),
            ["core.conversation.has_message", "kernel.identity.owns_resource.v1"],
        )
        self.assertEqual(
            [relation.relation_type for relation in object_relations],
            ["core.message.has_content_object"],
        )
        self.assertEqual(
            [
                (
                    participant.role,
                    participant.target_type,
                    participant.target_id,
                    participant.position,
                )
                for relation in conversation_relations
                if relation.relation_type == "core.conversation.has_message"
                for participant in relation.participants
            ],
            [
                ("conversation", RelationTargetType.BRANE, result.conversation_id, 1),
                ("message", RelationTargetType.BRANE, result.message_id, 2),
            ],
        )
        self.assertEqual(
            [
                (
                    participant.role,
                    participant.target_type,
                    participant.target_id,
                    participant.position,
                )
                for participant in object_relations[0].participants
            ],
            [
                ("message", RelationTargetType.BRANE, result.message_id, 1),
                ("content", RelationTargetType.OBJECT, result.content_object_id, 2),
            ],
        )
        self.assertEqual(
            sorted(relation.relation_type for relation in message_relations),
            [
                "core.conversation.has_message",
                "core.message.has_content_object",
            ],
        )
        self.assertEqual(
            [event.event_type for event in events],
            [
                "kernel.brane.created",
                "kernel.relation.created",
                "kernel.brane.created",
                "kernel.relation.created",
                "kernel.relation.created",
            ],
        )
        self.assertTrue(all(event.actor_id == "local-user" for event in events))
        for event in events:
            self.assertNotIn("Hello graph", str(event.payload))

    def test_create_text_message_rejects_missing_source_contract_before_object_write(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            before_branes = read_branes(database_path(app_home), limit=10)
            before_events = read_events_after(database_path(app_home), after_sequence=0, limit=100)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "core conversations source contract is unavailable.",
            ):
                create_text_message(
                    home=app_home,
                    plugin_source_roots=(),
                    text="Hello graph",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

            branes = read_branes(database_path(app_home), limit=10)
            events = read_events_after(database_path(app_home), after_sequence=0, limit=100)
            object_files = tuple((app_home / "objects").rglob("*"))

        self.assertEqual(branes, before_branes)
        self.assertEqual(events, before_events)
        self.assertEqual([path for path in object_files if path.is_file()], [])

    def test_create_text_message_rejects_uninitialized_database_file_before_object_write(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            database_path(app_home).touch()

            with self.assertRaisesRegex(
                ConversationCommandError,
                "Conversation graph could not be recorded.",
            ):
                create_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    text="Hello graph",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

            object_files = tuple((app_home / "objects").rglob("*"))

        self.assertEqual([path for path in object_files if path.is_file()], [])

    def test_create_text_message_rolls_back_content_with_graph(
        self,
    ) -> None:
        text = "residual content after graph failure"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            before_branes = read_branes(database_path(app_home), limit=10)
            before_events = read_events_after(database_path(app_home), after_sequence=0, limit=100)

            from branespace.data_layer.sqlite.substrate.content.store import (
                SQLiteStructuredContentStore,
            )

            original = SQLiteStructuredContentStore.publish

            def fail_after_publish(store, **kwargs):
                original(store, **kwargs)
                raise BraneValidationError("forced failure after content insert")

            with (
                patch.object(
                    SQLiteStructuredContentStore,
                    "publish",
                    autospec=True,
                    side_effect=fail_after_publish,
                ),
                self.assertRaisesRegex(
                    ConversationCommandError,
                    "Conversation graph could not be recorded.",
                ) as raised,
            ):
                create_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    text=text,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

            branes = read_branes(database_path(app_home), limit=10)
            events = read_events_after(database_path(app_home), after_sequence=0, limit=100)

            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) FROM structured_content_objects"
                    ).fetchone()[0],
                    0,
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) FROM structured_content_references"
                    ).fetchone()[0],
                    0,
                )
            self.assertFalse(any(p.is_file() for p in (app_home / "objects").rglob("*")))
            self.assertEqual(branes, before_branes)
            self.assertEqual(events, before_events)
            self.assertNotIn(text, str(raised.exception))

    def test_create_text_message_preserves_existing_content_object_when_graph_write_fails(
        self,
    ) -> None:
        text = "preexisting graph failure content"
        content_bytes = message_content_bytes_from_text(text)
        content_object_id = ObjectId.from_bytes(content_bytes)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            before_branes = read_branes(database_path(app_home), limit=10)
            before_events = read_events_after(database_path(app_home), after_sequence=0, limit=100)
            object_store = LocalObjectStore(root=app_home / "objects")
            object_store.put(content_bytes)

            with (
                patch(
                    "branespace.app.services.agents.conversations.messages.commands.record_message_graph_in_current_transaction",
                    side_effect=BraneValidationError("forced relation failure."),
                ),
                self.assertRaisesRegex(
                    ConversationCommandError,
                    "Conversation graph could not be recorded.",
                ),
            ):
                create_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    text=text,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

            still_stored = object_store.get(content_object_id)
            branes = read_branes(database_path(app_home), limit=10)
            events = read_events_after(database_path(app_home), after_sequence=0, limit=100)

            self.assertEqual(still_stored, content_bytes)
            self.assertEqual(branes, before_branes)
            self.assertEqual(events, before_events)

    def test_create_text_message_allows_whitespace_only_text_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            result = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text=" \n\t ",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

            content_bytes = read_content(app_home, result)

        self.assertEqual(
            content_bytes,
            b'{"blocks":[{"text":" \\n\\t ","type":"text"}],"schema_id":"core.message.content.v1"}',
        )

    def test_create_text_message_rejects_empty_text_without_echoing_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                ConversationCommandError,
                "message content is invalid.",
            ) as raised:
                create_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    text="",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

        self.assertFalse(app_home.exists())
        self.assertNotIn("text", str(raised.exception).lower())

    def test_create_text_message_denies_local_http_origin_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                ConversationCommandError,
                "conversation command is not allowed from this origin.",
            ):
                create_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    text="Hello graph",
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

        self.assertFalse(app_home.exists())


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def append_fixture_event(app_home: Path, event_type: str) -> Event:
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=event_type,
            actor_id=None,
            source="test.fixture",
            payload={},
        )


if __name__ == "__main__":
    unittest.main()


def read_content(home, result):
    from branespace.app.services.agents.conversations.messages.content import MessageContentReader

    provider = SQLiteConversationStorageProvider(database_path(home))
    with provider.session(readonly=True) as session, session.read_snapshot():
        return MessageContentReader(session.structured_content, result.message_id).get(
            ObjectId(result.content_object_id)
        )
