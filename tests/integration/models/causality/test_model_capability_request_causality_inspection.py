from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.agents.conversations import (
    inspect_capability_invocation_model_request_links,
    inspect_model_invocation_capability_request_links,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from tests.support.conversations.events import (
    append_capability_trace_event,
    append_model_invocation_event,
)
from tests.support.conversations.relations import create_sqlite_relation, record_causality
from tests.support.substrate.home import initialized_home


class ModelCapabilityRequestCausalityInspectionTests(unittest.TestCase):
    def test_both_anchors_return_the_same_model_capability_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            recorded = record_causality(app_home, model_event.id, trace_event.id)

            model = inspect_model_invocation_capability_request_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                model_invocation_event_id=model_event.id,
            )
            capability = inspect_capability_invocation_model_request_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                capability_invocation_trace_event_id=trace_event.id,
            )

        self.assertEqual(model.model_invocation_event_id, model_event.id)
        self.assertTrue(model.model_invocation_event.found)
        self.assertEqual(model.model_invocation_event.terminal_state, "completed")
        self.assertEqual(capability.capability_invocation_trace_event_id, trace_event.id)
        self.assertTrue(capability.trace_event.found)
        self.assertEqual(capability.trace_event.invocation_state, "succeeded")

        for anchor, result in (("model", model), ("capability", capability)):
            with self.subTest(anchor=anchor):
                self.assertIsNone(result.database_error)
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
                self.assertEqual(relation.model_invocation_event.terminal_state, "completed")
                self.assertEqual(
                    relation.model_invocation_event.selected_model_id, "deterministic.echo"
                )
                self.assertEqual(relation.trace_event.invocation_id, "capability-invocation-1")
                self.assertEqual(relation.trace_event.invocation_state, "succeeded")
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
            relation_id = create_sqlite_relation(
                app_home,
                relation_type=CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
                participants=(
                    _event_participant("wrong_model_role", model_event.id, position=1),
                    _event_participant("capability_invocation_event", trace_event.id, position=2),
                ),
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
            relation_id = create_sqlite_relation(
                app_home,
                relation_type=CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
                participants=(
                    _event_participant("model_invocation_event", model_event.id, position=1),
                    _event_participant("capability_invocation_event", trace_event.id, position=2),
                    _event_participant("extra", extra_event.id, position=3),
                ),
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


def _event_participant(role: str, event_id: str, *, position: int) -> RelationParticipant:
    return RelationParticipant(
        role=role, target_type=RelationTargetType.EVENT, target_id=event_id, position=position
    )


if __name__ == "__main__":
    unittest.main()
