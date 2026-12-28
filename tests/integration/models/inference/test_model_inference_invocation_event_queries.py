from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path

from branespace.app.services.models.inference.contracts import (
    CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.app.services.models.inference.invocation_event_queries import (
    inspect_delegated_model_inference_trace_parent_links,
    inspect_model_invocation_delegated_model_inference_links,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from tests.support.models.inference_invocations import (
    create_model_provenance_relation,
    delegated_model_relation_fixture,
)
from tests.support.substrate.home import sqlite_storage_provider


@contextmanager
def _delegation(request_text):
    with tempfile.TemporaryDirectory() as tmpdir:
        yield delegated_model_relation_fixture(Path(tmpdir), request_text=request_text)


def _inspect_parent(home, event_id):
    return inspect_model_invocation_delegated_model_inference_links(
        home=home,
        storage_provider=sqlite_storage_provider(home),
        model_invocation_event_id=event_id,
    )


def _inspect_child(home, event_id):
    return inspect_delegated_model_inference_trace_parent_links(
        home=home,
        storage_provider=sqlite_storage_provider(home),
        trace_event_id=event_id,
    )


def _link_events(
    connection,
    case,
    parent_id,
    child_id,
    *,
    child_role="child_model_inference_trace_event",
    intent_id=None,
):
    participants = (
        RelationParticipant(
            "parent_model_invocation_event", RelationTargetType.EVENT, parent_id, 1
        ),
        RelationParticipant(child_role, RelationTargetType.EVENT, child_id, 2),
    )
    if intent_id is not None:
        participants += (
            RelationParticipant("delegation_intent_event", RelationTargetType.EVENT, intent_id, 3),
        )
    relation_id = f"{case}-delegated-model-relation"
    create_model_provenance_relation(
        connection,
        relation_id=relation_id,
        relation_type=CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE,
        participants=participants,
    )
    return relation_id


def _relation(result, relation_id):
    return next(relation for relation in result.relations if relation.relation_id == relation_id)


class DelegatedModelInferenceInspectionQueryTests(unittest.TestCase):
    def test_parent_anchor_reports_malformed_relation_participants_without_crashing(self) -> None:
        with _delegation("delegated malformed") as (app_home, parent_id, child_id):
            with closing(connect_database(database_path(app_home))) as connection:
                link = _link_events(
                    connection, "malformed", parent_id, child_id, child_role="wrong_child_role"
                )

            result = _inspect_parent(app_home, parent_id)

        self.assertEqual(result.relation_count, 2)
        malformed = _relation(result, link)
        self.assertEqual(
            malformed.relation_error,
            "child model inference trace event participant missing",
        )
        self.assertEqual(malformed.parent_model_invocation_event_id, parent_id)
        self.assertIsNone(malformed.child_model_inference_trace_event_id)
        self.assertFalse(malformed.child_trace_event.found)

    def test_parent_anchor_reports_missing_child_trace_event_as_relation_diagnostic(
        self,
    ) -> None:
        with _delegation("delegated missing child") as (app_home, parent_id, _):
            with closing(connect_database(database_path(app_home))) as connection:
                link = _link_events(
                    connection, "missing-child", parent_id, "missing-child-trace-event"
                )

            result = _inspect_parent(app_home, parent_id)

        missing_child = _relation(result, link)
        self.assertEqual(missing_child.relation_error, "child trace event not found")
        self.assertFalse(missing_child.child_trace_event.found)
        self.assertEqual(
            missing_child.child_model_inference_trace_event_id, "missing-child-trace-event"
        )

    def test_child_anchor_reports_missing_parent_model_event_as_relation_diagnostic(
        self,
    ) -> None:
        with _delegation("delegated missing parent") as (app_home, _, child_id):
            with closing(connect_database(database_path(app_home))) as connection:
                link = _link_events(
                    connection, "missing-parent", "missing-parent-model-event", child_id
                )

            result = _inspect_child(app_home, child_id)

        missing_parent = _relation(result, link)
        self.assertEqual(
            missing_parent.relation_error,
            "parent model invocation event not found",
        )
        self.assertFalse(missing_parent.parent_model_invocation_event.found)
        self.assertEqual(
            missing_parent.parent_model_invocation_event_id,
            "missing-parent-model-event",
        )


if __name__ == "__main__":
    unittest.main()
