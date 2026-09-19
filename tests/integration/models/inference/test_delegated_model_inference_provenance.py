from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.models.inference.contracts import (
    CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.app.services.models.inference.invocation_event_queries import (
    inspect_delegated_model_inference_trace_parent_links,
    inspect_model_invocation_delegated_model_inference_links,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from tests.support.models.inference_invocations import (
    delegated_model_relation_fixture,
)
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
)


class DelegatedModelInferenceProvenanceTests(unittest.TestCase):
    def test_valid_link_has_distinct_parent_and_child_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, parent_event_id, child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="valid delegated provenance",
            )

            parent_result = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                model_invocation_event_id=parent_event_id,
            )
            child_result = inspect_delegated_model_inference_trace_parent_links(
                home=app_home,
                trace_event_id=child_trace_event_id,
            )

        self.assertEqual(parent_result.relation_count, 1)
        parent_relation = parent_result.relations[0]
        self.assertIsNone(parent_relation.relation_error)
        self.assertIsNotNone(parent_relation.parent_model_invocation_event.invocation_id)
        self.assertIsNotNone(parent_relation.child_trace_event.invocation_id)
        self.assertNotEqual(
            parent_relation.parent_model_invocation_event.invocation_id,
            parent_relation.child_trace_event.invocation_id,
        )
        self.assertEqual(
            parent_relation.child_trace_event.caller_plugin_id,
            parent_relation.parent_model_invocation_event.selected_provider_plugin_id,
        )
        self.assertNotEqual(
            parent_relation.child_trace_event.selected_provider_id,
            parent_relation.parent_model_invocation_event.selected_provider_id,
        )
        self.assertEqual(child_result.relation_count, 1)
        self.assertIsNone(child_result.relations[0].relation_error)

    def test_semantically_impossible_links_are_rejected_from_both_anchors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, parent_event_id, _child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="invalid delegated provenance",
            )
            parent_result = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                model_invocation_event_id=parent_event_id,
            )
            parent = parent_result.model_invocation_event
            assert parent.invocation_id is not None

            cases = (
                (
                    "wrong-caller",
                    "ai.branespace.fixture.unrelated_caller",
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    "wrong-caller-child-invocation",
                    MODEL_INFER_CAPABILITY_NAME,
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    "child trace caller does not match parent selected provider plugin",
                ),
                (
                    "same-provider",
                    MODEL_PROVIDER_PLUGIN_ID,
                    MODEL_PROVIDER_ID,
                    MODEL_PROVIDER_PLUGIN_ID,
                    "same-provider-child-invocation",
                    MODEL_INFER_CAPABILITY_NAME,
                    MODEL_PROVIDER_ID,
                    "child trace provider matches parent selected provider",
                ),
                (
                    "missing-child-invocation",
                    MODEL_PROVIDER_PLUGIN_ID,
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    None,
                    MODEL_INFER_CAPABILITY_NAME,
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    "child trace invocation id missing",
                ),
                (
                    "same-invocation",
                    MODEL_PROVIDER_PLUGIN_ID,
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    parent.invocation_id,
                    MODEL_INFER_CAPABILITY_NAME,
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    "parent and child invocation ids must be distinct",
                ),
                (
                    "wrong-selected-capability",
                    MODEL_PROVIDER_PLUGIN_ID,
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    "wrong-selected-capability-child-invocation",
                    "device.control",
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    "child trace selected capability unsupported",
                ),
                (
                    "wrong-requested-provider",
                    MODEL_PROVIDER_PLUGIN_ID,
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    "wrong-requested-provider-child-invocation",
                    MODEL_INFER_CAPABILITY_NAME,
                    "ai.branespace.fixture.unrelated_provider",
                    "child trace requested provider does not match selected provider",
                ),
                (
                    "late-child",
                    MODEL_PROVIDER_PLUGIN_ID,
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    "late-child-invocation",
                    MODEL_INFER_CAPABILITY_NAME,
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    "child trace event must precede parent terminal event",
                ),
            )
            expected_errors = {}
            child_trace_event_ids = {}
            for (
                case_name,
                child_caller_plugin_id,
                child_provider_id,
                child_provider_plugin_id,
                child_invocation_id,
                child_selected_capability_name,
                child_requested_provider_id,
                expected_error,
            ) in cases:
                child_trace_event_ids[case_name] = append_child_trace_relation(
                    app_home=app_home,
                    relation_id=f"{case_name}-delegated-relation",
                    parent_event_id=parent_event_id,
                    child_invocation_id=child_invocation_id,
                    child_caller_plugin_id=child_caller_plugin_id,
                    child_provider_id=child_provider_id,
                    child_provider_plugin_id=child_provider_plugin_id,
                    child_selected_capability_name=child_selected_capability_name,
                    child_requested_provider_id=child_requested_provider_id,
                )
                expected_errors[case_name] = expected_error

            inspected_parent = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                model_invocation_event_id=parent_event_id,
            )
            parent_errors = {
                relation.relation_id: relation.relation_error
                for relation in inspected_parent.relations
            }
            child_errors = {}
            for case_name, trace_event_id in child_trace_event_ids.items():
                inspected_child = inspect_delegated_model_inference_trace_parent_links(
                    home=app_home,
                    trace_event_id=trace_event_id,
                )
                relation = next(
                    relation
                    for relation in inspected_child.relations
                    if relation.relation_id == f"{case_name}-delegated-relation"
                )
                child_errors[case_name] = relation.relation_error

        for case_name, expected_error in expected_errors.items():
            self.assertEqual(
                parent_errors[f"{case_name}-delegated-relation"],
                expected_error,
            )
            self.assertEqual(child_errors[case_name], expected_error)


def append_child_trace_relation(
    *,
    app_home: Path,
    relation_id: str,
    parent_event_id: str,
    child_invocation_id: str | None,
    child_caller_plugin_id: str,
    child_provider_id: str,
    child_provider_plugin_id: str,
    child_selected_capability_name: str,
    child_requested_provider_id: str,
) -> str:
    with closing(connect_database(database_path(app_home))) as connection:
        event_store = SQLiteEventStore(connection)
        child_trace_event = event_store.append(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=child_caller_plugin_id,
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=capability_invocation_trace_payload(
                invocation_id=child_invocation_id,
                command_name="delegated provenance fixture",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=child_caller_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                requested_provider_id=child_requested_provider_id,
                selected_provider_id=child_provider_id,
                selected_provider_plugin_id=child_provider_plugin_id,
                selected_capability_name=child_selected_capability_name,
                selected_risk_class="high",
                invocation_state="succeeded",
                invocation_reason="delegated provenance fixture",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            ),
        )
        source_event = event_store.append(
            event_type="kernel.test.delegated_provenance_relation_source",
            actor_id="test-user",
            source="test",
            payload={},
        )
        SQLiteRelationStore(connection).create_relation(
            relation_id=relation_id,
            relation_type=CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE,
            participants=(
                RelationParticipant(
                    role="parent_model_invocation_event",
                    target_type=RelationTargetType.EVENT,
                    target_id=parent_event_id,
                    position=1,
                ),
                RelationParticipant(
                    role="child_model_inference_trace_event",
                    target_type=RelationTargetType.EVENT,
                    target_id=child_trace_event.id,
                    position=2,
                ),
            ),
            source_event_id=source_event.id,
        )
    return child_trace_event.id


if __name__ == "__main__":
    unittest.main()
