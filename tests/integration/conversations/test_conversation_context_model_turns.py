from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations import (
    CONVERSATION_CONTEXT_MODEL_TURN_COMMAND,
    CONVERSATION_CONTEXT_MODEL_TURN_COMPLETED_REASON,
    CONVERSATION_CONTEXT_MODEL_TURN_EMPTY_CONTEXT_REASON,
    ConversationCommandError,
    append_text_message,
    create_text_message,
    run_context_bound_conversation_model_turn,
    window_conversation_messages,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.agents.conversations.turns.context_model_turns import (
    CONVERSATION_CONTEXT_MODEL_TURN_INPUT_PROVENANCE_NOT_RECORDED_REASON,
    CONVERSATION_CONTEXT_MODEL_TURN_TERMINAL_EVENT_NOT_RECORDED_REASON,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.relations.store import read_relations_for_target
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.branes import BraneValidationError
from tests.support.conversations.fixtures import (
    CONVERSATION_PLUGIN_SOURCE_ROOT,
    message_text_blocks,
)
from tests.support.conversations.relations import attach_extra_text_content_object
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)


class ContextBoundConversationModelTurnTests(unittest.TestCase):
    def test_missing_command_origin_fails_before_home_or_runtime_work(self) -> None:
        for command_origin in (None, ""):
            with (
                self.subTest(command_origin=command_origin),
                patch(
                    "branespace.app.services.agents.conversations.turns.context_model_turns.resolve_home"
                ) as resolve_home,
                self.assertRaisesRegex(
                    ConversationCommandError,
                    "conversation command is not allowed from this origin.",
                ),
            ):
                run_context_bound_conversation_model_turn(
                    home=Path("/unused"),
                    plugin_source_roots=(),
                    conversation_id="unused-conversation",
                    input_text="unused input",
                    caller_plugin_id="unused.caller",
                    provider_id="unused.provider",
                    model_id="unused.model",
                    message_limit=1,
                    text_character_budget=1,
                    command_origin=command_origin,
                    storage_provider=SQLiteConversationStorageProvider(
                        database_path(Path("/unused"))
                    ),
                )
            resolve_home.assert_not_called()

    def test_successful_context_bound_turn_uses_prior_context_and_records_input_provenance(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="prior one",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )
            appended = append_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=created.conversation_id,
                text="prior two",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            result = run_context_bound_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=created.conversation_id,
                input_text="current question",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                message_limit=5,
                text_character_budget=200,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=False,
                storage_provider=storage,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )
            invocation_relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=result.terminal_event_id or "",
                limit=10,
            )

        self.assertEqual(result.command_name, CONVERSATION_CONTEXT_MODEL_TURN_COMMAND)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.reason, CONVERSATION_CONTEXT_MODEL_TURN_COMPLETED_REASON)
        self.assertEqual(
            result.selected_context_message_ids,
            (created.message_id, appended.message_id),
        )
        self.assertEqual(result.context_included_count, 2)
        self.assertEqual(result.context_omitted_count, 0)
        self.assertIsNotNone(result.submitted_message_id)
        self.assertIsNotNone(result.model_output_message_id)
        self.assertEqual(result.terminal_event_type, MODEL_INVOCATION_COMPLETED_EVENT_TYPE)
        self.assertEqual(result.trace_state, "recorded")
        self.assertEqual(len(result.input_provenance_relation_ids), 3)
        self.assertIsNotNone(result.output_provenance_relation_id)
        self.assertEqual(result.output_text_blocks, ())
        self.assertEqual(window.returned_count, 4)
        self.assertEqual(
            message_text_blocks(window),
            (
                "prior one",
                "prior two",
                "current question",
                "scoped: prior one prior two current question",
            ),
        )
        self.assertEqual(
            sum(
                1
                for relation in invocation_relations
                if relation.relation_type
                == CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE
            ),
            3,
        )
        self.assertNotIn("prior one", repr(result))
        self.assertNotIn("current question", repr(result))
        self.assertNotIn("scoped:", repr(result))

    def test_whitespace_only_history_is_preserved_through_context_model_invocation(
        self,
    ) -> None:
        history_text = " \n\t "
        current_text = "current question"
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text=history_text,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            result = run_context_bound_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=created.conversation_id,
                input_text=current_text,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                message_limit=5,
                text_character_budget=200,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=True,
                storage_provider=storage,
            )
            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        expected_output = f"scoped: {history_text} {current_text}"
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.selected_context_message_ids, (created.message_id,))
        self.assertEqual(result.output_text_blocks, (expected_output,))
        self.assertEqual(
            message_text_blocks(window),
            (history_text, current_text, expected_output),
        )

    def test_empty_selected_context_fails_before_submitted_message_append(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="too long for budget",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            result = run_context_bound_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=created.conversation_id,
                input_text="must not append",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                message_limit=5,
                text_character_budget=1,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(result.state, "failed")
        self.assertEqual(result.reason, CONVERSATION_CONTEXT_MODEL_TURN_EMPTY_CONTEXT_REASON)
        self.assertEqual(result.selected_context_message_ids, ())
        self.assertIsNone(result.submitted_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(message_text_blocks(window), ("too long for budget",))
        self.assertNotIn("must not append", repr(result))

    def test_ambiguous_context_message_is_not_sent_to_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="prior safe",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )
            attach_extra_text_content_object(
                app_home,
                message_id=created.message_id,
                text="ambiguous secret",
            )

            result = run_context_bound_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=created.conversation_id,
                input_text="must not append",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                message_limit=5,
                text_character_budget=200,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )
            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(result.state, "failed")
        self.assertEqual(result.reason, CONVERSATION_CONTEXT_MODEL_TURN_EMPTY_CONTEXT_REASON)
        self.assertEqual(result.selected_context_message_ids, ())
        self.assertEqual(result.context_included_count, 0)
        self.assertEqual(result.context_omitted_count, 1)
        self.assertIsNone(result.submitted_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(window.returned_count, 1)
        self.assertEqual(len(window.messages[0].content_objects), 2)
        self.assertNotIn("ambiguous secret", repr(result))

    def test_provider_failure_keeps_submitted_message_and_records_input_provenance_when_terminal_exists(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir), provider_raises=True)
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="prior context",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            result = run_context_bound_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=created.conversation_id,
                input_text="provider fails",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                message_limit=5,
                text_character_budget=200,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(result.state, "failed")
        self.assertIsNotNone(result.submitted_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(len(result.input_provenance_relation_ids), 2)
        self.assertEqual(message_text_blocks(window), ("prior context", "provider fails"))

    def test_input_provenance_failure_prevents_output_message(self) -> None:
        import branespace.app.services.agents.conversations.turns.context_model_turns as service

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="prior context",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            with patch.object(
                service,
                "_record_input_provenance_relations",
                side_effect=service.MessageGraphWriteError("forced input provenance failure."),
            ):
                result = run_context_bound_conversation_model_turn(
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    conversation_id=created.conversation_id,
                    input_text="no output should persist",
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    message_limit=5,
                    text_character_budget=200,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=storage,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(result.state, "failed")
        self.assertIsNotNone(result.submitted_message_id)
        self.assertEqual(result.input_provenance_relation_ids, ())
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(message_text_blocks(window), ("prior context", "no output should persist"))

    def test_input_provenance_batch_failure_rolls_back_all_input_relations(self) -> None:
        import branespace.app.services.agents.conversations.messages.message_graph as message_graph

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="prior context",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )
            original_write_links = message_graph._write_model_invocation_links
            written_before_fail: list[str] = []

            def fail_after_first_link(
                registry, scope, message_ids, terminal_event_id, relation_type, actor_id
            ):
                ids = tuple(message_ids)
                self.assertEqual(len(ids), 2)
                first = original_write_links(
                    registry, scope, ids[:1], terminal_event_id, relation_type, actor_id
                )
                written_before_fail.extend(first)
                raise BraneValidationError("forced second relation failure.")

            with patch.object(
                message_graph,
                "_write_model_invocation_links",
                side_effect=fail_after_first_link,
            ):
                result = run_context_bound_conversation_model_turn(
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    conversation_id=created.conversation_id,
                    input_text="rollback provenance",
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    message_limit=5,
                    text_character_budget=200,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=storage,
                )

            invocation_relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=result.terminal_event_id or "",
                limit=10,
            )
            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(len(written_before_fail), 1)
        self.assertIsNotNone(result.terminal_event_id)
        self.assertEqual(result.state, "failed")
        self.assertEqual(
            result.reason,
            CONVERSATION_CONTEXT_MODEL_TURN_INPUT_PROVENANCE_NOT_RECORDED_REASON,
        )
        self.assertIsNotNone(result.submitted_message_id)
        self.assertEqual(result.input_provenance_relation_ids, ())
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(message_text_blocks(window), ("prior context", "rollback provenance"))
        self.assertEqual(
            sum(
                1
                for relation in invocation_relations
                if relation.relation_type
                == CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE
            ),
            0,
        )

    def test_missing_terminal_event_is_reported_before_provider_failure(self) -> None:
        import branespace.app.services.agents.conversations.turns.context_model_turns as service

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir), provider_raises=True)
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="prior context",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            with patch.object(service, "terminal_model_fact", return_value=None):
                result = run_context_bound_conversation_model_turn(
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    conversation_id=created.conversation_id,
                    input_text="provider fails",
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    message_limit=5,
                    text_character_budget=200,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=storage,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
                storage_provider=storage,
            )

        self.assertEqual(result.state, "failed")
        self.assertEqual(
            result.reason,
            CONVERSATION_CONTEXT_MODEL_TURN_TERMINAL_EVENT_NOT_RECORDED_REASON,
        )
        self.assertIsNotNone(result.submitted_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(result.input_provenance_relation_ids, ())
        self.assertEqual(message_text_blocks(window), ("prior context", "provider fails"))

    def test_reveal_output_returns_text_blocks_when_explicitly_requested(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="prior context",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )

            result = run_context_bound_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=created.conversation_id,
                input_text="show output",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                message_limit=5,
                text_character_budget=200,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=True,
                storage_provider=storage,
            )

        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.output_text_blocks, ("scoped: prior context show output",))


if __name__ == "__main__":
    unittest.main()
