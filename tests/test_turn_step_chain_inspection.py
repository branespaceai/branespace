from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.conversations import (
    append_capability_result_message,
    create_text_message,
    inspect_turn_step_chain,
    record_model_capability_request_causality,
)
from branespace.app.services.conversations.contracts import (
    CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.test_conversation_model_turns import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.test_model_capability_request_causality import (
    append_capability_trace_event,
    append_model_invocation_event,
    initialized_home,
)


class TurnStepChainInspectionTests(unittest.TestCase):
    def test_complete_chain_reports_existing_causality_result_and_follow_up_links(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            recorded = record_model_capability_request_causality(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            result_message = append_capability_result_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace_event.id,
                text_blocks=("private capability result",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            follow_up_event = append_model_invocation_event(
                app_home,
                terminal_state="completed",
            )
            input_relation_id = create_model_input_relation(
                app_home,
                message_id=result_message.message_id,
                terminal_event_id=follow_up_event.id,
            )

            result = inspect_turn_step_chain(
                home=app_home,
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                capability_result_message_id=result_message.message_id,
                follow_up_model_invocation_event_id=follow_up_event.id,
            )

        self.assertIsNone(result.database_error)
        self.assertTrue(result.model_invocation_event.found)
        self.assertEqual(result.model_invocation_event.terminal_state, "completed")
        self.assertTrue(result.trace_event.found)
        self.assertEqual(result.trace_event.invocation_state, "succeeded")
        self.assertEqual(result.causality_relation_count, 1)
        self.assertEqual(result.causality_relations[0].relation_id, recorded.relation_id)
        self.assertIsNone(result.causality_diagnostic)
        self.assertEqual(result.capability_result_message_ids, (result_message.message_id,))
        self.assertTrue(result.capability_result_message_selected)
        self.assertIsNone(result.capability_result_message_diagnostic)
        self.assertIsNotNone(result.follow_up_model_invocation_event)
        self.assertEqual(result.follow_up_input_relation_ids, (input_relation_id,))
        self.assertEqual(result.follow_up_input_message_ids, (result_message.message_id,))
        self.assertEqual(
            result.follow_up_result_input_message_ids,
            (result_message.message_id,),
        )
        self.assertIsNone(result.follow_up_diagnostic)
        self.assertNotIn("private capability result", repr(result))

    def test_missing_causality_relation_reports_diagnostic_without_hiding_result_message(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            result_message = append_capability_result_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace_event.id,
                text_blocks=("private capability result",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_turn_step_chain(
                home=app_home,
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                capability_result_message_id=result_message.message_id,
                follow_up_model_invocation_event_id=None,
            )

        self.assertEqual(result.causality_relation_count, 0)
        self.assertEqual(result.causality_diagnostic, "causality relation missing")
        self.assertEqual(result.capability_result_message_ids, (result_message.message_id,))
        self.assertTrue(result.capability_result_message_selected)
        self.assertIsNone(result.follow_up_model_invocation_event)
        self.assertEqual(result.follow_up_input_message_ids, ())

    def test_duplicate_capability_result_relations_are_surfaced(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            record_model_capability_request_causality(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            result_message = append_capability_result_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace_event.id,
                text_blocks=("private capability result",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            duplicate_relation_id = create_capability_result_relation(
                app_home,
                message_id=result_message.message_id,
                trace_event_id=trace_event.id,
            )

            result = inspect_turn_step_chain(
                home=app_home,
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                capability_result_message_id=None,
                follow_up_model_invocation_event_id=None,
            )

        self.assertEqual(
            result.capability_result_message_ids.count(result_message.message_id),
            2,
        )
        self.assertIn(
            duplicate_relation_id,
            getattr(result, "capability_result_message_relation_ids", ()),
        )

    def test_follow_up_missing_result_input_reports_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            record_model_capability_request_causality(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            result_message = append_capability_result_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace_event.id,
                text_blocks=("private capability result",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            follow_up_event = append_model_invocation_event(
                app_home,
                terminal_state="completed",
            )

            result = inspect_turn_step_chain(
                home=app_home,
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                capability_result_message_id=result_message.message_id,
                follow_up_model_invocation_event_id=follow_up_event.id,
            )

        self.assertEqual(result.follow_up_input_relation_ids, ())
        self.assertEqual(result.follow_up_input_message_ids, ())
        self.assertEqual(result.follow_up_result_input_message_ids, ())
        self.assertEqual(
            result.follow_up_diagnostic,
            "capability result message not used as follow-up input",
        )

    def test_missing_database_does_not_create_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / "missing-home"

            result = inspect_turn_step_chain(
                home=app_home,
                model_invocation_event_id="missing-model-event",
                capability_invocation_trace_event_id="missing-trace-event",
                capability_result_message_id=None,
                follow_up_model_invocation_event_id=None,
            )

        self.assertEqual(result.database_error, "database missing")
        self.assertFalse(app_home.exists())
        self.assertFalse(result.model_invocation_event.found)
        self.assertFalse(result.trace_event.found)
        self.assertEqual(result.causality_relation_count, 0)


def create_model_input_relation(
    app_home: Path,
    *,
    message_id: str,
    terminal_event_id: str,
) -> str:
    with closing(connect_database(database_path(app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        registry = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=SQLiteEventStore(connection),
            transactions=transactions,
        )
        with transactions.transaction() as scope:
            relation = registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        role="message",
                        target_type=RelationTargetType.BRANE,
                        target_id=message_id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="model_invocation_event",
                        target_type=RelationTargetType.EVENT,
                        target_id=terminal_event_id,
                        position=2,
                    ),
                ),
                actor_id="test",
            )
    return relation.id


def create_capability_result_relation(
    app_home: Path,
    *,
    message_id: str,
    trace_event_id: str,
) -> str:
    with closing(connect_database(database_path(app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        registry = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=SQLiteEventStore(connection),
            transactions=transactions,
        )
        with transactions.transaction() as scope:
            relation = registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        role="message",
                        target_type=RelationTargetType.BRANE,
                        target_id=message_id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="capability_invocation_event",
                        target_type=RelationTargetType.EVENT,
                        target_id=trace_event_id,
                        position=2,
                    ),
                ),
                actor_id="test",
            )
    return relation.id


if __name__ == "__main__":
    unittest.main()
