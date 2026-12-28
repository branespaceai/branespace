from __future__ import annotations

import unittest
from unittest.mock import patch

from branespace.app.services.agents.conversations import (
    CONVERSATION_CONTEXT_MODEL_TURN_EMPTY_CONTEXT_REASON,
    run_context_bound_conversation_model_turn,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.agents.conversations.turns.context_model_turns import (
    CONVERSATION_CONTEXT_MODEL_TURN_INPUT_PROVENANCE_NOT_RECORDED_REASON,
    CONVERSATION_CONTEXT_MODEL_TURN_TERMINAL_EVENT_NOT_RECORDED_REASON,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.relations.store import read_relations_for_target
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.branes import BraneValidationError
from tests.integration.conversations.fixtures import content_window, model_turn_home
from tests.support.conversations.fixtures import (
    message_text_blocks,
)
from tests.support.conversations.relations import attach_extra_text_content_object
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
)


def _run_context_turn(
    home, storage, roots, conversation_id, text, *, text_character_budget: int = 200, **options
):
    return run_context_bound_conversation_model_turn(
        home=home,
        storage_provider=storage,
        plugin_source_roots=roots,
        conversation_id=conversation_id,
        input_text=text,
        caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
        provider_id=SCOPED_MODEL_PROVIDER_ID,
        model_id="deterministic.echo",
        message_limit=5,
        text_character_budget=text_character_budget,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        **options,
    )


class ContextBoundConversationModelTurnTests(unittest.TestCase):
    def test_ambiguous_context_message_is_not_sent_to_provider(self) -> None:
        with model_turn_home("prior safe") as (app_home, storage, plugin_source_roots, created):
            attach_extra_text_content_object(
                app_home,
                message_id=created.message_id,
                text="ambiguous secret",
            )

            result = _run_context_turn(
                app_home, storage, plugin_source_roots, created.conversation_id, "must not append"
            )
            window = content_window(app_home, storage, created.conversation_id)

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
        with model_turn_home("prior context", provider_raises=True) as (
            app_home,
            storage,
            plugin_source_roots,
            created,
        ):
            result = _run_context_turn(
                app_home, storage, plugin_source_roots, created.conversation_id, "provider fails"
            )

            window = content_window(app_home, storage, created.conversation_id)

        self.assertEqual(result.state, "failed")
        self.assertIsNotNone(result.submitted_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(len(result.input_provenance_relation_ids), 2)
        self.assertEqual(message_text_blocks(window), ("prior context", "provider fails"))

    def test_input_provenance_batch_failure_rolls_back_all_input_relations(self) -> None:
        import branespace.app.services.agents.conversations.messages.message_graph as message_graph

        with model_turn_home("prior context") as (app_home, storage, plugin_source_roots, created):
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
                result = _run_context_turn(
                    app_home,
                    storage,
                    plugin_source_roots,
                    created.conversation_id,
                    "rollback provenance",
                )

            invocation_relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=result.terminal_event_id or "",
                limit=10,
            )
            window = content_window(app_home, storage, created.conversation_id)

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

        with model_turn_home("prior context", provider_raises=True) as (
            app_home,
            storage,
            plugin_source_roots,
            created,
        ):
            with patch.object(service, "terminal_model_fact", return_value=None):
                result = _run_context_turn(
                    app_home,
                    storage,
                    plugin_source_roots,
                    created.conversation_id,
                    "provider fails",
                )

            window = content_window(app_home, storage, created.conversation_id)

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
        with model_turn_home("prior context") as (app_home, storage, plugin_source_roots, created):
            result = _run_context_turn(
                app_home,
                storage,
                plugin_source_roots,
                created.conversation_id,
                "show output",
                reveal_output=True,
            )

        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.output_text_blocks, ("scoped: prior context show output",))


if __name__ == "__main__":
    unittest.main()
