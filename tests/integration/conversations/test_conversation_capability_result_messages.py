from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.conversations import (
    CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND,
    ConversationCommandError,
    append_capability_result_message,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_event_result_by_id
from branespace.data_layer.sqlite.substrate.relations.store import read_relations_for_target
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.integration.conversations.fixtures import (
    content_window,
    seed_sqlite_text,
    seeded_conversation,
)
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
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class ConversationCapabilityResultMessageTests(unittest.TestCase):
    def _rejected_append(
        self,
        home,
        seed,
        trace_event_id,
        expected_error,
        *,
        text_blocks=("must not append",),
        source_root=CONVERSATION_PLUGIN_SOURCE_ROOT,
    ):
        with self.assertRaisesRegex(ConversationCommandError, expected_error) as raised:
            append_capability_result_message(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                plugin_source_roots=(source_root,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace_event_id,
                text_blocks=text_blocks,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        window = content_window(home, sqlite_storage_provider(home), seed.conversation_id)
        return window, raised

    def _assert_seed_only(self, window):
        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))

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
        with seeded_conversation("seed") as (app_home, seed):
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

            window = content_window(
                app_home, sqlite_storage_provider(app_home), seed.conversation_id
            )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="brane",
                target_id=result.message_id,
                limit=10,
            )
            provenance_relation = next(
                relation
                for relation in relations
                if relation.id == result.capability_result_provenance_relation_id
            )
            link_event = read_event_result_by_id(
                database_path(app_home), event_id=provenance_relation.source_event_id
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
        assert link_event is not None and link_event.event is not None
        self.assertEqual(link_event.event.actor_id, "local-user")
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
        with seeded_conversation("seed") as (app_home, seed):
            window, _ = self._rejected_append(
                app_home,
                seed,
                "missing-trace-event",
                "capability invocation trace event was not found",
            )

        self._assert_seed_only(window)

    def test_wrong_type_trace_event_appends_no_message(self) -> None:
        with seeded_conversation("seed") as (app_home, seed):
            event = append_event(app_home, event_type="kernel.unrelated", payload={"ok": True})

            window, _ = self._rejected_append(
                app_home, seed, event.id, "expected kernel.capability.invocation.traced"
            )

        self._assert_seed_only(window)

    def test_wrong_source_trace_event_appends_no_message(self) -> None:
        with seeded_conversation("seed") as (app_home, seed):
            event = append_event(
                app_home,
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                payload=capability_trace_payload(),
                source="wrong.source",
            )

            window, _ = self._rejected_append(
                app_home, seed, event.id, "capability invocation trace event is invalid"
            )

        self._assert_seed_only(window)

    def test_malformed_trace_event_appends_no_message(self) -> None:
        with seeded_conversation("seed") as (app_home, seed):
            event = append_event(
                app_home,
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                payload={"schema_version": 1, "invocation_reason": "never leak this"},
            )

            window, raised = self._rejected_append(
                app_home, seed, event.id, "capability invocation trace event is invalid"
            )

        self.assertNotIn("never leak this", str(raised.exception))
        self._assert_seed_only(window)

    def test_stale_source_contract_appends_no_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            seed = seed_sqlite_text(app_home, "seed")
            trace = append_capability_trace_event(app_home)
            stale_source_root = write_stale_core_conversations_manifest(root)

            window, _ = self._rejected_append(
                app_home,
                seed,
                trace.id,
                "core conversations source contract is unavailable",
                source_root=stale_source_root,
            )

        self._assert_seed_only(window)

    def test_invalid_text_blocks_append_no_message(self) -> None:
        with seeded_conversation("seed") as (app_home, seed):
            trace = append_capability_trace_event(app_home)

            window, _ = self._rejected_append(
                app_home, seed, trace.id, "message content is invalid", text_blocks=()
            )

        self._assert_seed_only(window)


if __name__ == "__main__":
    unittest.main()
