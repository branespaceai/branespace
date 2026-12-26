from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.conversations import (
    inspect_capability_invocation_model_request_links,
    inspect_model_invocation_capability_request_links,
    record_model_capability_request_causality,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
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
from tests.support.conversations.events import (
    append_capability_trace_event,
    append_model_invocation_event,
)
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.support.substrate.home import initialized_home


class ModelCapabilityRequestCausalityInspectionTests(unittest.TestCase):
    def test_model_anchor_returns_requested_capability_metadata(self) -> None:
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

            result = inspect_model_invocation_capability_request_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                model_invocation_event_id=model_event.id,
            )

        self.assertIsNone(result.database_error)
        self.assertEqual(result.model_invocation_event_id, model_event.id)
        self.assertTrue(result.model_invocation_event.found)
        self.assertEqual(result.model_invocation_event.terminal_state, "completed")
        self.assertEqual(result.relation_count, 1)
        relation = result.relations[0]
        self.assertEqual(relation.relation_id, recorded.relation_id)
        self.assertEqual(
            relation.relation_type,
            CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
        )
        self.assertEqual(relation.model_invocation_event_id, model_event.id)
        self.assertEqual(relation.capability_invocation_trace_event_id, trace_event.id)
        self.assertIsNone(relation.relation_error)
        self.assertEqual(relation.model_invocation_event.selected_model_id, "deterministic.echo")
        self.assertEqual(relation.trace_event.invocation_id, "capability-invocation-1")
        self.assertEqual(relation.trace_event.invocation_state, "succeeded")
        self.assertNotIn("private model output", repr(result))
        self.assertNotIn("private capability result", repr(result))

    def test_capability_anchor_returns_requesting_model_metadata(self) -> None:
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

            result = inspect_capability_invocation_model_request_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                capability_invocation_trace_event_id=trace_event.id,
            )

        self.assertIsNone(result.database_error)
        self.assertEqual(result.capability_invocation_trace_event_id, trace_event.id)
        self.assertTrue(result.trace_event.found)
        self.assertEqual(result.trace_event.invocation_state, "succeeded")
        self.assertEqual(result.relation_count, 1)
        relation = result.relations[0]
        self.assertEqual(relation.relation_id, recorded.relation_id)
        self.assertEqual(relation.model_invocation_event_id, model_event.id)
        self.assertEqual(relation.capability_invocation_trace_event_id, trace_event.id)
        self.assertIsNone(relation.relation_error)
        self.assertEqual(relation.model_invocation_event.terminal_state, "completed")
        self.assertEqual(relation.trace_event.capability_name, "fixture.search")
        self.assertNotIn("private model output", repr(result))
        self.assertNotIn("private capability result", repr(result))

    def test_missing_database_does_not_create_home_for_model_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / "missing-home"

            result = inspect_model_invocation_capability_request_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                model_invocation_event_id="missing-model-event",
            )
            self.assertFalse(app_home.exists())

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertFalse(result.model_invocation_event.found)
        self.assertEqual(result.relation_count, 0)

    def test_missing_database_does_not_create_home_for_capability_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / "missing-home"

            result = inspect_capability_invocation_model_request_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                capability_invocation_trace_event_id="missing-trace-event",
            )
            self.assertFalse(app_home.exists())

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertFalse(result.trace_event.found)
        self.assertEqual(result.relation_count, 0)

    def test_malformed_relation_participant_reports_relation_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            relation_id = create_malformed_model_anchor_relation(
                app_home,
                model_event_id=model_event.id,
                trace_event_id=trace_event.id,
            )

            result = inspect_model_invocation_capability_request_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                model_invocation_event_id=model_event.id,
            )

        self.assertEqual(result.relation_count, 1)
        self.assertEqual(result.relations[0].relation_id, relation_id)
        self.assertEqual(
            result.relations[0].relation_error,
            "model invocation event participant missing",
        )

    def test_extra_relation_participant_reports_relation_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            extra_event = append_model_invocation_event(app_home, terminal_state="completed")
            relation_id = create_extra_participant_model_anchor_relation(
                app_home,
                model_event_id=model_event.id,
                trace_event_id=trace_event.id,
                extra_event_id=extra_event.id,
            )

            result = inspect_model_invocation_capability_request_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                model_invocation_event_id=model_event.id,
            )

        self.assertEqual(result.relation_count, 1)
        self.assertEqual(result.relations[0].relation_id, relation_id)
        self.assertEqual(
            result.relations[0].relation_error,
            "relation participants invalid",
        )


def create_malformed_model_anchor_relation(
    app_home: Path,
    *,
    model_event_id: str,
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
                relation_type=CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        role="wrong_model_role",
                        target_type=RelationTargetType.EVENT,
                        target_id=model_event_id,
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


def create_extra_participant_model_anchor_relation(
    app_home: Path,
    *,
    model_event_id: str,
    trace_event_id: str,
    extra_event_id: str,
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
                relation_type=CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        role="model_invocation_event",
                        target_type=RelationTargetType.EVENT,
                        target_id=model_event_id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="capability_invocation_event",
                        target_type=RelationTargetType.EVENT,
                        target_id=trace_event_id,
                        position=2,
                    ),
                    RelationParticipant(
                        role="extra",
                        target_type=RelationTargetType.EVENT,
                        target_id=extra_event_id,
                        position=3,
                    ),
                ),
                actor_id="test",
            )
    return relation.id


if __name__ == "__main__":
    unittest.main()
