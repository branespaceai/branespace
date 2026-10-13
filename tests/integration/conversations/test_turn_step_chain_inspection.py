from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.conversations import (
    append_capability_result_message,
    create_text_message,
    inspect_turn_step_chain,
    record_model_capability_request_causality,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.support.conversations import selected as native_fixture
from tests.support.conversations.events import (
    append_capability_trace_event,
    append_model_invocation_event,
)
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.support.conversations.relations import create_model_input_relation
from tests.support.substrate.home import initialized_home


class TurnStepChainInspectionTests(unittest.TestCase):
    def test_complete_chain_reports_existing_causality_result_and_follow_up_links(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            recorded = record_model_capability_request_causality(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            result_message = append_capability_result_message(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            result_message = append_capability_result_message(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace_event.id,
                text_blocks=("private capability result",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_turn_step_chain(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            result_message = append_capability_result_message(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            result_message = append_capability_result_message(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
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
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                model_invocation_event_id="missing-model-event",
                capability_invocation_trace_event_id="missing-trace-event",
                capability_result_message_id=None,
                follow_up_model_invocation_event_id=None,
            )

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertFalse(app_home.exists())
        self.assertFalse(result.model_invocation_event.found)
        self.assertFalse(result.trace_event.found)
        self.assertEqual(result.causality_relation_count, 0)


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


class SelectedTurnStepContract:
    def test_one_native_snapshot_prevents_a_mixed_chain_during_concurrent_write(self):
        from json import loads
        from threading import Event, Thread

        from branespace.app.services.agents.conversations.messages.storage import registry_for

        self.chain()
        extra = self.command(
            "append-text-message",
            self.created["conversation_id"],
            "--plugin-source-root",
            str(CONVERSATION_PLUGIN_SOURCE_ROOT),
            "--text",
            "concurrent private input",
        )
        ready = Event()
        failures = []

        def write():
            try:
                with self.provider.session() as session, session.transaction() as scope:
                    session.require_participants(scope)
                    registry_for(session).create_relation_in_current_transaction(
                        scope=scope,
                        relation_type="core.message.used_as_model_invocation_input",
                        actor_id=None,
                        participants=(
                            RelationParticipant(
                                "message", RelationTargetType.BRANE, extra["message_id"], 1
                            ),
                            RelationParticipant(
                                "model_invocation_event",
                                RelationTargetType.EVENT,
                                self.follow_up.id,
                                2,
                            ),
                        ),
                    )
                    ready.set()
            except Exception as error:
                failures.append(type(error).__name__)
                ready.set()

        writer = Thread(target=write, daemon=True)

        def configure(session, index, readonly):
            original = session.relations.list_relations_for_target_by_types

            def read(**values):
                result = original(**values)
                if writer.ident is None:
                    writer.start()
                    self.assertTrue(
                        ready.wait(5), "native writer did not reach its commit boundary"
                    )
                return result

            session.relations.list_relations_for_target_by_types = read

        intercepted = native_fixture.SessionIntercept(self.provider, configure)
        try:
            code, output, error = self.with_provider(intercepted, *self.chain_arguments())
        finally:
            if writer.ident is not None:
                writer.join(8)
        self.assertFalse(writer.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual((code, error), (0, ""))
        self.assertEqual(intercepted.sessions, [True])
        inspected = loads(output)
        self.assertIsNone(inspected["database_error"])
        self.assertEqual(inspected["follow_up_input_message_ids"], [self.result["message_id"]])
        later = self.command(*self.chain_arguments())
        self.assertEqual(
            set(later["follow_up_input_message_ids"]),
            {self.result["message_id"], extra["message_id"]},
        )

    def test_forged_early_or_late_relation_withholds_the_entire_chain(self):
        from dataclasses import replace
        from json import loads

        self.chain()
        head = self.event_head()
        for source_id in (
            self.recorded["relation_source_event_id"],
            self.input_relation.source_event_id,
        ):

            def configure(session, index, readonly, source_id=source_id):
                original = session.events.get_event

                def read(event_id):
                    event = original(event_id)
                    return (
                        replace(
                            event,
                            payload={**event.payload, "relation_type": "invalid.substitution"},
                        )
                        if event_id == source_id
                        else event
                    )

                session.events.get_event = read

            code, output, error = self.with_provider(
                native_fixture.SessionIntercept(self.provider, configure), *self.chain_arguments()
            )
            self.assertEqual((code, error), (0, ""))
            inspected = loads(output)
            self.assertEqual(inspected["database_error"], "Conversation storage is unavailable.")
            self.assertEqual(inspected["causality_relations"], [])
            self.assertEqual(inspected["capability_result_message_ids"], [])
            self.assertEqual(inspected["follow_up_input_message_ids"], [])
            self.assertFalse(inspected["model_invocation_event"]["found"])
            self.assertFalse(inspected["trace_event"]["found"])
        self.assertEqual(self.event_head(), head)

    def test_failed_snapshot_cleanup_withholds_the_entire_chain(self):
        from contextlib import contextmanager
        from json import loads

        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        self.chain()

        def configure(session, index, readonly):
            original = session.read_snapshot

            @contextmanager
            def snapshot():
                with original():
                    yield
                raise TransactionRollbackOutcomeUnknownError("private cleanup diagnostic")

            session.read_snapshot = snapshot

        code, output, error = self.with_provider(
            native_fixture.SessionIntercept(self.provider, configure), *self.chain_arguments()
        )
        self.assertEqual((code, error), (0, ""))
        self.assertNotIn("private cleanup diagnostic", output)
        inspected = loads(output)
        self.assertEqual(inspected["database_error"], "Conversation storage is unavailable.")
        self.assertEqual(inspected["causality_relations"], [])
        self.assertEqual(inspected["capability_result_message_ids"], [])
        self.assertEqual(inspected["follow_up_input_message_ids"], [])

    def test_cli_inspects_complete_selected_chain_without_writes(self):
        self.chain()
        head = self.event_head()
        inspected = self.command(*self.chain_arguments())
        self.assertIsNone(inspected["database_error"])
        self.assertEqual(inspected["causality_relation_count"], 1)
        self.assertIsNone(inspected["causality_diagnostic"])
        self.assertEqual(inspected["capability_result_message_ids"], [self.result["message_id"]])
        self.assertEqual(
            inspected["follow_up_result_input_message_ids"], [self.result["message_id"]]
        )
        self.assertEqual(inspected["follow_up_input_relation_ids"], [self.input_relation.id])
        self.assertIsNone(inspected["follow_up_diagnostic"])
        self.assertNotIn("private result representation", repr(inspected))
        self.assertEqual(self.event_head(), head)


class SQLiteSelectedTurnStepTests(SelectedTurnStepContract, native_fixture.SQLiteProvenanceFixture):
    pass


class PostgreSQLSelectedTurnStepTests(
    SelectedTurnStepContract, native_fixture.PostgreSQLProvenanceFixture
):
    pass


if __name__ == "__main__":
    unittest.main()
