from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.conversations import (
    CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND,
    ConversationCommandError,
    append_capability_result_message,
    create_text_message,
    window_conversation_messages,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.relations.store import read_relations_for_target
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.conversations.events import (
    append_capability_trace_event,
    append_event,
    capability_trace_payload,
)
from tests.support.conversations.fixtures import (
    CONVERSATION_PLUGIN_SOURCE_ROOT,
    message_text_blocks,
    write_stale_core_conversations_manifest,
)
from tests.support.substrate.home import initialized_home


class ConversationCapabilityResultMessageTests(unittest.TestCase):
    def test_missing_command_origin_fails_before_home_or_database_work(self) -> None:
        for command_origin in (None, ""):
            with (
                self.subTest(command_origin=command_origin),
                patch(
                    "branespace.app.services.agents.conversations.messages.capability_result_messages.resolve_home"
                ) as resolve_home,
                self.assertRaisesRegex(
                    ConversationCommandError,
                    "conversation command is not allowed from this origin.",
                ),
            ):
                append_capability_result_message(
                    storage_provider=SQLiteConversationStorageProvider(
                        database_path(Path("/unused"))
                    ),
                    home=Path("/unused"),
                    plugin_source_roots=(),
                    conversation_id="unused-conversation",
                    trace_event_id="unused-trace",
                    text_blocks=("unused",),
                    command_origin=command_origin,
                )
            resolve_home.assert_not_called()

    def test_append_capability_result_message_records_graph_and_provenance(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            trace = append_capability_trace_event(app_home)

            result = append_capability_result_message(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace.id,
                text_blocks=("weather: clear",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="brane",
                target_id=result.message_id,
                limit=10,
            )

        self.assertEqual(
            result.command_name,
            CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND,
        )
        self.assertEqual(result.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(result.conversation_id, seed.conversation_id)
        self.assertNotEqual(result.message_id, seed.message_id)
        self.assertEqual(result.trace_event_id, trace.id)
        self.assertEqual(result.trace_event_type, CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)
        self.assertEqual(result.trace_invocation_id, "capability-invocation-1")
        self.assertEqual(result.trace_invocation_state, "succeeded")
        self.assertEqual(result.trace_capability_name, "fixture.search")
        self.assertEqual(result.trace_selected_provider_id, "fixture.search.default")
        self.assertEqual(
            result.trace_selected_provider_plugin_id,
            "ai.branespace.fixture.search",
        )
        self.assertEqual(window.returned_count, 2)
        self.assertEqual(message_text_blocks(window), ("seed", "weather: clear"))
        self.assertNotIn("weather: clear", repr(result))

        relation_types = [relation.relation_type for relation in relations]
        self.assertIn(
            CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
            relation_types,
        )
        self.assertNotIn(
            CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
            relation_types,
        )
        provenance_relation = next(
            relation
            for relation in relations
            if relation.id == result.capability_result_provenance_relation_id
        )
        self.assertEqual(
            [
                (
                    participant.role,
                    participant.target_type.value,
                    participant.target_id,
                    participant.position,
                )
                for participant in provenance_relation.participants
            ],
            [
                ("message", "brane", result.message_id, 1),
                ("capability_invocation_event", "event", trace.id, 2),
            ],
        )

    def test_missing_trace_event_appends_no_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

            with self.assertRaisesRegex(
                ConversationCommandError,
                "capability invocation trace event was not found",
            ):
                append_capability_result_message(
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                    home=app_home,
                    plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                    conversation_id=seed.conversation_id,
                    trace_event_id="missing-trace-event",
                    text_blocks=("must not append",),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))

    def test_wrong_type_trace_event_appends_no_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            event = append_event(app_home, event_type="kernel.unrelated", payload={"ok": True})

            with self.assertRaisesRegex(
                ConversationCommandError,
                "expected kernel.capability.invocation.traced",
            ):
                append_capability_result_message(
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                    home=app_home,
                    plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                    conversation_id=seed.conversation_id,
                    trace_event_id=event.id,
                    text_blocks=("must not append",),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))

    def test_wrong_source_trace_event_appends_no_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            event = append_event(
                app_home,
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                payload=capability_trace_payload(),
                source="wrong.source",
            )

            with self.assertRaisesRegex(
                ConversationCommandError,
                "capability invocation trace event is invalid",
            ):
                append_capability_result_message(
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                    home=app_home,
                    plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                    conversation_id=seed.conversation_id,
                    trace_event_id=event.id,
                    text_blocks=("must not append",),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))

    def test_malformed_trace_event_appends_no_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            event = append_event(
                app_home,
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                payload={"schema_version": 1, "invocation_reason": "never leak this"},
            )

            with self.assertRaisesRegex(
                ConversationCommandError,
                "capability invocation trace event is invalid",
            ) as raised:
                append_capability_result_message(
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                    home=app_home,
                    plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                    conversation_id=seed.conversation_id,
                    trace_event_id=event.id,
                    text_blocks=("must not append",),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertNotIn("never leak this", str(raised.exception))
        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))

    def test_stale_source_contract_appends_no_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            trace = append_capability_trace_event(app_home)
            stale_source_root = write_stale_core_conversations_manifest(root)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "core conversations source contract is unavailable",
            ):
                append_capability_result_message(
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                    home=app_home,
                    plugin_source_roots=(stale_source_root,),
                    conversation_id=seed.conversation_id,
                    trace_event_id=trace.id,
                    text_blocks=("must not append",),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))

    def test_invalid_text_blocks_append_no_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            trace = append_capability_trace_event(app_home)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "message content is invalid",
            ):
                append_capability_result_message(
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                    home=app_home,
                    plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                    conversation_id=seed.conversation_id,
                    trace_event_id=trace.id,
                    text_blocks=(),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))


if __name__ == "__main__":
    unittest.main()
