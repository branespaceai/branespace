from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.conversations import (
    CONVERSATION_MODEL_TURN_COMMAND,
    CONVERSATION_MODEL_TURN_COMPLETED_REASON,
    ConversationCommandError,
    create_text_message,
    run_conversation_model_turn,
    window_conversation_messages,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_events_after
from branespace.data_layer.sqlite.substrate.relations.store import read_relations_for_target
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.branes import BraneValidationError
from tests.support.conversations.fixtures import (
    CONVERSATION_PLUGIN_SOURCE_ROOT,
    message_text_blocks,
    write_stale_core_conversations_manifest,
)
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)


class ConversationModelTurnTests(unittest.TestCase):
    def test_missing_command_origin_fails_before_home_or_runtime_work(self) -> None:
        for command_origin in (None, ""):
            with (
                self.subTest(command_origin=command_origin),
                patch(
                    "branespace.app.services.agents.conversations.turns.model_turns.resolve_home"
                ) as resolve_home,
                self.assertRaisesRegex(
                    ConversationCommandError,
                    "conversation command is not allowed from this origin.",
                ),
            ):
                run_conversation_model_turn(
                    home=Path("/unused"),
                    plugin_source_roots=(),
                    conversation_id="unused-conversation",
                    input_text="unused input",
                    caller_plugin_id="unused.caller",
                    provider_id="unused.provider",
                    model_id="unused.model",
                    command_origin=command_origin,
                )
            resolve_home.assert_not_called()

    def test_successful_turn_appends_user_and_model_output_with_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = run_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="hello turn",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=False,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
            )
            events = read_events_after(database_path(app_home), after_sequence=0, limit=100)
            output_relations = read_relations_for_target(
                database_path(app_home),
                target_type="brane",
                target_id=result.model_output_message_id or "",
                limit=10,
            )

        self.assertEqual(result.command_name, CONVERSATION_MODEL_TURN_COMMAND)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.reason, CONVERSATION_MODEL_TURN_COMPLETED_REASON)
        self.assertIsNotNone(result.user_message_id)
        self.assertIsNotNone(result.user_content_object_id)
        self.assertIsNotNone(result.model_invocation_id)
        self.assertEqual(result.selected_provider_id, SCOPED_MODEL_PROVIDER_ID)
        self.assertIsNotNone(result.selected_provider_plugin_id)
        self.assertEqual(result.selected_model_id, "deterministic.echo")
        self.assertIsNotNone(result.terminal_event_id)
        self.assertEqual(result.terminal_event_type, MODEL_INVOCATION_COMPLETED_EVENT_TYPE)
        self.assertEqual(result.trace_state, "recorded")
        self.assertIsNotNone(result.trace_event_id)
        self.assertIsNotNone(result.model_output_message_id)
        self.assertIsNotNone(result.output_content_object_id)
        self.assertIsNotNone(result.input_provenance_relation_id)
        self.assertIsNotNone(result.output_provenance_relation_id)
        self.assertEqual(result.output_text_blocks, ())
        self.assertEqual(window.returned_count, 3)
        self.assertEqual(
            message_text_blocks(window),
            ("seed", "hello turn", "scoped: hello turn"),
        )
        self.assertIn(
            MODEL_INVOCATION_STARTED_EVENT_TYPE,
            [event.event_type for event in events],
        )
        self.assertIn(
            MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            [event.event_type for event in events],
        )
        self.assertIn(
            CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
            [relation.relation_type for relation in output_relations],
        )
        self.assertNotIn("scoped: hello turn", str(result))

    def test_whitespace_only_turn_is_preserved_through_model_invocation(self) -> None:
        input_text = " \n\t "
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = run_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text=input_text,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=True,
            )
            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
            )

        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.output_text_blocks, (f"scoped: {input_text}",))
        self.assertEqual(
            message_text_blocks(window),
            ("seed", input_text, f"scoped: {input_text}"),
        )

    def test_authority_denial_appends_no_user_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = run_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="blocked",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
            )

        self.assertEqual(result.state, "failed")
        self.assertIsNone(result.user_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))

    def test_missing_provider_id_fails_before_user_message_append(self) -> None:
        input_text = "implicit provider must not route"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = run_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text=input_text,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=None,  # type: ignore[arg-type]
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=True,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
            )

        self.assertEqual(result.state, "failed")
        self.assertEqual(
            result.reason,
            "conversation model turn pre-admission failed.",
        )
        self.assertIsNone(result.user_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))
        self.assertNotIn(input_text, str(result))

    def test_empty_or_padded_provider_id_fails_before_user_message_append(self) -> None:
        for provider_id in ("", " " + SCOPED_MODEL_PROVIDER_ID):
            with self.subTest(provider_id=provider_id), tempfile.TemporaryDirectory() as tmpdir:
                app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
                plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
                grant_scoped_model_infer(app_home, model_id="deterministic.echo")
                seed = create_text_message(
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    text="seed",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

                result = run_conversation_model_turn(
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    conversation_id=seed.conversation_id,
                    input_text="invalid provider id must not append",
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=provider_id,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

                window = window_conversation_messages(
                    home=app_home,
                    conversation_id=seed.conversation_id,
                    limit=10,
                    include_content=True,
                )

            self.assertEqual(result.state, "failed")
            self.assertEqual(
                result.reason,
                "conversation model turn pre-admission failed.",
            )
            self.assertIsNone(result.user_message_id)
            self.assertIsNone(result.model_output_message_id)
            self.assertEqual(window.returned_count, 1)
            self.assertEqual(message_text_blocks(window), ("seed",))

    def test_missing_provenance_source_contract_appends_no_user_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            full_plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            stale_core_source_root = write_stale_core_conversations_manifest(root)
            stale_plugin_source_roots = (stale_core_source_root, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=full_plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            with self.assertRaisesRegex(
                ConversationCommandError,
                "core conversations source contract is unavailable.",
            ):
                run_conversation_model_turn(
                    home=app_home,
                    plugin_source_roots=stale_plugin_source_roots,
                    conversation_id=seed.conversation_id,
                    input_text="must not append",
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
            )

        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))

    def test_provider_failure_keeps_user_message_without_output_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(
                Path(tmpdir),
                provider_raises=True,
            )
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = run_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="provider fails",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
            )

        self.assertEqual(result.state, "failed")
        self.assertIsNotNone(result.user_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(window.returned_count, 2)
        self.assertEqual(message_text_blocks(window), ("seed", "provider fails"))

    def test_generated_output_provenance_failure_rolls_back_model_output_message(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            from branespace.app.services.agents.conversations.messages.message_graph import (
                SQLiteRelationStore,
            )

            original_create_relation = SQLiteRelationStore.create_relation

            def fail_generated_relation(
                self: SQLiteRelationStore,
                *,
                relation_id: str,
                relation_type: str,
                participants: object,
                source_event_id: str,
                weight: float = 1.0,
                schema_version: int = 1,
            ) -> object:
                if relation_type == CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE:
                    raise BraneValidationError("forced generated relation failure.")
                return original_create_relation(
                    self,
                    relation_id=relation_id,
                    relation_type=relation_type,
                    participants=participants,  # type: ignore[arg-type]
                    source_event_id=source_event_id,
                    weight=weight,
                    schema_version=schema_version,
                )

            with patch(
                "branespace.app.services.agents.conversations.messages.message_graph."
                "SQLiteRelationStore.create_relation",
                autospec=True,
                side_effect=fail_generated_relation,
            ):
                result = run_conversation_model_turn(
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    conversation_id=seed.conversation_id,
                    input_text="relation failure",
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=seed.conversation_id,
                limit=10,
                include_content=True,
            )

        self.assertEqual(result.state, "failed")
        self.assertEqual(
            result.reason,
            "conversation model turn output message could not be recorded.",
        )
        self.assertIsNotNone(result.user_message_id)
        self.assertEqual(window.returned_count, 2)
        self.assertEqual(message_text_blocks(window), ("seed", "relation failure"))
        self.assertNotIn("scoped: relation failure", message_text_blocks(window))
        self.assertIsNone(result.model_output_message_id)
        self.assertIsNone(result.output_content_object_id)
        self.assertIsNone(result.output_provenance_relation_id)

    def test_reveal_output_returns_text_blocks_when_explicitly_requested(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = run_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="hello reveal",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=True,
            )

        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.output_text_blocks, ("scoped: hello reveal",))


if __name__ == "__main__":
    unittest.main()
