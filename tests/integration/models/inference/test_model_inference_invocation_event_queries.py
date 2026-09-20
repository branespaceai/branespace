from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path

from branespace.app.services.models.inference.contracts import (
    CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.app.services.models.inference.invocation_event_queries import (
    inspect_delegated_model_inference_trace_parent_links,
    inspect_model_invocation_delegated_model_inference_links,
    read_model_invocation_terminal_event_after,
)
from branespace.app.services.models.inference.invocation_events import (
    MODEL_RESPONSE_VALID_REASON,
    model_invocation_context_from_prepared,
    record_model_invocation_terminal_event,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import (
    SQLiteEventStore,
    read_latest_event_sequence,
)
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_PROVIDER_ERROR_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
)
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from tests.support.models.inference_invocations import (
    delegated_model_relation_fixture,
    prepared_scoped_invocation,
)
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
    MODEL_CALLER_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
)
from tests.support.models.scoped_authority import (
    grant_scoped_model_infer,
    scoped_fixture,
)


class ModelInvocationTerminalEventQueryTests(unittest.TestCase):
    def test_completed_terminal_event_after_captured_sequence_returns_terminal_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None
            db_path = database_path(app_home)
            after_sequence = read_latest_event_sequence(db_path)

            for number in range(75):
                record_model_invocation_terminal_event(
                    app_home=app_home,
                    context=replace(context, invocation_id=f"unrelated-{number}"),
                    terminal_state="completed",
                    terminal_reason=MODEL_RESPONSE_VALID_REASON,
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=None,
                )
            completed = record_model_invocation_terminal_event(
                app_home=app_home,
                context=context,
                terminal_state="completed",
                terminal_reason=MODEL_RESPONSE_VALID_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

            result = read_model_invocation_terminal_event_after(
                db_path,
                invocation_id=context.invocation_id,
                after_sequence=after_sequence,
            )

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.event_id, completed.id)
        self.assertEqual(result.sequence, completed.sequence)
        self.assertEqual(result.event_type, MODEL_INVOCATION_COMPLETED_EVENT_TYPE)
        self.assertEqual(result.terminal_state, "completed")
        self.assertIsNone(result.provider_failure_code)

    def test_failed_terminal_query_projects_current_and_legacy_provider_failure_code(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None
            db_path = database_path(app_home)
            after_sequence = read_latest_event_sequence(db_path)

            current = record_model_invocation_terminal_event(
                app_home=app_home,
                context=context,
                terminal_state="failed",
                terminal_reason=MODEL_PROVIDER_FAILED_REASON,
                provider_error_type=MODEL_PROVIDER_ERROR_TYPE,
                provider_error_reason="timeout",
                response_error=None,
            )
            current_result = read_model_invocation_terminal_event_after(
                db_path,
                invocation_id=context.invocation_id,
                after_sequence=after_sequence,
            )
            legacy_payload = dict(current.payload)
            legacy_payload["provider_error_reason"] = MODEL_PROVIDER_FAILED_REASON
            with closing(connect_database(db_path)) as connection:
                legacy = SQLiteEventStore(connection).append(
                    event_type=MODEL_INVOCATION_FAILED_EVENT_TYPE,
                    actor_id=context.caller_plugin_id,
                    source=MODEL_INVOCATION_EVENT_SOURCE,
                    payload=legacy_payload,
                )
            legacy_result = read_model_invocation_terminal_event_after(
                db_path,
                invocation_id=context.invocation_id,
                after_sequence=current.sequence,
            )

        self.assertIsNotNone(current_result)
        assert current_result is not None
        self.assertEqual(current_result.provider_failure_code, "timeout")
        self.assertIsNotNone(legacy_result)
        assert legacy_result is not None
        self.assertEqual(legacy_result.event_id, legacy.id)
        self.assertEqual(legacy_result.provider_failure_code, "provider_failed")

    def test_after_sequence_and_different_invocation_id_return_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None
            db_path = database_path(app_home)

            completed = record_model_invocation_terminal_event(
                app_home=app_home,
                context=context,
                terminal_state="completed",
                terminal_reason=MODEL_RESPONSE_VALID_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

            after_result = read_model_invocation_terminal_event_after(
                db_path,
                invocation_id=context.invocation_id,
                after_sequence=completed.sequence,
            )
            different_invocation_result = read_model_invocation_terminal_event_after(
                db_path,
                invocation_id="other-invocation",
                after_sequence=0,
            )

        self.assertIsNone(after_result)
        self.assertIsNone(different_invocation_result)

    def test_malformed_terminal_event_payloads_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None
            db_path = database_path(app_home)
            after_sequence = read_latest_event_sequence(db_path)
            with closing(connect_database(db_path)) as connection:
                store = SQLiteEventStore(connection)
                store.append(
                    event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                    actor_id=context.caller_plugin_id,
                    source="test",
                    payload={
                        "invocation_id": context.invocation_id,
                        "terminal_state": "completed",
                    },
                )
                store.append(
                    event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                    actor_id=context.caller_plugin_id,
                    source=MODEL_INVOCATION_EVENT_SOURCE,
                    payload={
                        "invocation_id": context.invocation_id,
                        "terminal_state": "completed",
                        "response_data_persisted": True,
                    },
                )

            result = read_model_invocation_terminal_event_after(
                db_path,
                invocation_id=context.invocation_id,
                after_sequence=after_sequence,
            )

        self.assertIsNone(result)


class DelegatedModelInferenceInspectionQueryTests(unittest.TestCase):
    def test_parent_model_invocation_anchor_returns_child_delegated_trace_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, parent_event_id, child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="delegated metadata",
            )

            result = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                model_invocation_event_id=parent_event_id,
            )

        self.assertIsNone(result.database_error)
        self.assertEqual(result.model_invocation_event_id, parent_event_id)
        self.assertTrue(result.model_invocation_event.found)
        self.assertEqual(result.model_invocation_event.terminal_state, "completed")
        self.assertEqual(result.model_invocation_event.caller_plugin_id, MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(result.model_invocation_event.selected_provider_id, MODEL_PROVIDER_ID)
        self.assertEqual(result.relation_count, 1)
        relation = result.relations[0]
        self.assertEqual(
            relation.relation_type,
            CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE,
        )
        self.assertEqual(relation.parent_model_invocation_event_id, parent_event_id)
        self.assertEqual(relation.child_model_inference_trace_event_id, child_trace_event_id)
        self.assertIsNotNone(relation.delegation_intent_event_id)
        self.assertIsNone(relation.relation_error)
        self.assertTrue(relation.child_trace_event.found)
        self.assertEqual(relation.child_trace_event.capability_name, "model.infer")
        self.assertEqual(relation.child_trace_event.caller_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
        self.assertEqual(
            relation.child_trace_event.selected_provider_id,
            DOWNSTREAM_MODEL_PROVIDER_ID,
        )
        self.assertEqual(
            relation.child_trace_event.selected_provider_plugin_id,
            DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
        )
        self.assertFalse(relation.child_trace_event.payload_persisted)
        self.assertFalse(relation.child_trace_event.response_data_persisted)
        intent = relation.delegation_intent_event
        self.assertTrue(intent.found)
        self.assertIsNone(intent.event_error)
        self.assertEqual(intent.original_caller_plugin_id, MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(intent.delegator_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
        self.assertEqual(intent.primary_provider_id, MODEL_PROVIDER_ID)
        self.assertEqual(intent.primary_provider_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
        self.assertEqual(intent.downstream_provider_id, DOWNSTREAM_MODEL_PROVIDER_ID)
        self.assertEqual(
            intent.downstream_provider_plugin_id,
            DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
        )
        self.assertEqual(intent.selected_model_id, "deterministic.echo")
        self.assertEqual(
            intent.execution_profile,
            MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
        )
        self.assertIsNotNone(intent.binding_digest)
        self.assertFalse(intent.payload_persisted)
        self.assertFalse(intent.response_data_persisted)
        assert intent.sequence is not None
        assert relation.child_trace_event.sequence is not None
        assert relation.parent_model_invocation_event.sequence is not None
        self.assertLess(intent.sequence, relation.child_trace_event.sequence)
        self.assertLess(
            relation.child_trace_event.sequence,
            relation.parent_model_invocation_event.sequence,
        )

    def test_child_delegated_trace_anchor_returns_parent_model_invocation_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, parent_event_id, child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="delegated inverse",
            )

            result = inspect_delegated_model_inference_trace_parent_links(
                home=app_home,
                trace_event_id=child_trace_event_id,
            )

        self.assertIsNone(result.database_error)
        self.assertEqual(result.trace_event_id, child_trace_event_id)
        self.assertTrue(result.trace_event.found)
        self.assertEqual(result.trace_event.invocation_state, "succeeded")
        self.assertEqual(result.trace_event.caller_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
        self.assertEqual(result.relation_count, 1)
        relation = result.relations[0]
        self.assertEqual(relation.child_model_inference_trace_event_id, child_trace_event_id)
        self.assertEqual(relation.parent_model_invocation_event_id, parent_event_id)
        self.assertIsNone(relation.relation_error)
        self.assertTrue(relation.parent_model_invocation_event.found)
        self.assertEqual(relation.parent_model_invocation_event.terminal_state, "completed")
        self.assertEqual(
            relation.parent_model_invocation_event.selected_provider_id,
            MODEL_PROVIDER_ID,
        )

    def test_parent_anchor_reports_malformed_relation_participants_without_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, parent_event_id, child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="delegated malformed",
            )
            with closing(connect_database(database_path(app_home))) as connection:
                source_event = SQLiteEventStore(connection).append(
                    event_type="kernel.test.relation_source",
                    actor_id="test-user",
                    source="test",
                    payload={},
                )
                SQLiteRelationStore(connection).create_relation(
                    relation_id="malformed-delegated-model-relation",
                    relation_type=(CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE),
                    participants=(
                        RelationParticipant(
                            role="parent_model_invocation_event",
                            target_type=RelationTargetType.EVENT,
                            target_id=parent_event_id,
                            position=1,
                        ),
                        RelationParticipant(
                            role="wrong_child_role",
                            target_type=RelationTargetType.EVENT,
                            target_id=child_trace_event_id,
                            position=2,
                        ),
                    ),
                    source_event_id=source_event.id,
                )

            result = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                model_invocation_event_id=parent_event_id,
            )

        self.assertEqual(result.relation_count, 2)
        malformed = next(
            relation
            for relation in result.relations
            if relation.relation_id == "malformed-delegated-model-relation"
        )
        self.assertEqual(
            malformed.relation_error,
            "child model inference trace event participant missing",
        )
        self.assertEqual(malformed.parent_model_invocation_event_id, parent_event_id)
        self.assertIsNone(malformed.child_model_inference_trace_event_id)
        self.assertFalse(malformed.child_trace_event.found)

    def test_parent_anchor_rejects_invalid_delegation_intent_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, parent_event_id, child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="delegated invalid intent",
            )
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteEventStore(connection)
                invalid_intent = store.append(
                    event_type="kernel.test.not_delegation_intent",
                    actor_id=MODEL_CALLER_PLUGIN_ID,
                    source="test",
                    payload={},
                )
                source_event = store.append(
                    event_type="kernel.test.relation_source",
                    actor_id="test-user",
                    source="test",
                    payload={},
                )
                SQLiteRelationStore(connection).create_relation(
                    relation_id="invalid-intent-delegated-model-relation",
                    relation_type=(CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE),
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
                            target_id=child_trace_event_id,
                            position=2,
                        ),
                        RelationParticipant(
                            role="delegation_intent_event",
                            target_type=RelationTargetType.EVENT,
                            target_id=invalid_intent.id,
                            position=3,
                        ),
                    ),
                    source_event_id=source_event.id,
                )

            result = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                model_invocation_event_id=parent_event_id,
            )

        invalid = next(
            relation
            for relation in result.relations
            if relation.relation_id == "invalid-intent-delegated-model-relation"
        )
        self.assertEqual(invalid.relation_error, "delegation intent event invalid")
        self.assertTrue(invalid.delegation_intent_event.found)
        self.assertEqual(
            invalid.delegation_intent_event.event_error,
            "delegation intent event type unsupported",
        )

    def test_parent_anchor_reports_non_model_infer_child_trace_as_relation_diagnostic(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, parent_event_id, _child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="delegated wrong capability",
            )
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteEventStore(connection)
                trace_event = store.append(
                    event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    actor_id="test-user",
                    source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                    payload=capability_invocation_trace_payload(
                        invocation_id="wrong-capability-trace",
                        command_name="test command",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
                        capability_name="filesystem.read",
                        requested_provider_id=None,
                        selected_provider_id="ai.branespace.fixture.filesystem.default",
                        selected_provider_plugin_id="ai.branespace.fixture.filesystem",
                        selected_capability_name="filesystem.read",
                        selected_risk_class="low",
                        invocation_state="succeeded",
                        invocation_reason="fixture trace",
                        provider_error_type=None,
                        provider_error_reason=None,
                        response_error=None,
                    ),
                )
                source_event = store.append(
                    event_type="kernel.test.relation_source",
                    actor_id="test-user",
                    source="test",
                    payload={},
                )
                SQLiteRelationStore(connection).create_relation(
                    relation_id="wrong-capability-delegated-model-relation",
                    relation_type=(CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE),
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
                            target_id=trace_event.id,
                            position=2,
                        ),
                    ),
                    source_event_id=source_event.id,
                )

            result = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                model_invocation_event_id=parent_event_id,
            )

        wrong_capability = next(
            relation
            for relation in result.relations
            if relation.relation_id == "wrong-capability-delegated-model-relation"
        )
        self.assertEqual(
            wrong_capability.relation_error,
            "child trace event capability unsupported",
        )
        self.assertTrue(wrong_capability.child_trace_event.found)
        self.assertEqual(wrong_capability.child_trace_event.capability_name, "filesystem.read")

    def test_parent_anchor_reports_missing_child_trace_event_as_relation_diagnostic(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, parent_event_id, _child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="delegated missing child",
            )
            with closing(connect_database(database_path(app_home))) as connection:
                source_event = SQLiteEventStore(connection).append(
                    event_type="kernel.test.relation_source",
                    actor_id="test-user",
                    source="test",
                    payload={},
                )
                SQLiteRelationStore(connection).create_relation(
                    relation_id="missing-child-delegated-model-relation",
                    relation_type=(CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE),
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
                            target_id="missing-child-trace-event",
                            position=2,
                        ),
                    ),
                    source_event_id=source_event.id,
                )

            result = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                model_invocation_event_id=parent_event_id,
            )

        missing_child = next(
            relation
            for relation in result.relations
            if relation.relation_id == "missing-child-delegated-model-relation"
        )
        self.assertEqual(missing_child.relation_error, "child trace event not found")
        self.assertFalse(missing_child.child_trace_event.found)
        self.assertEqual(
            missing_child.child_model_inference_trace_event_id, "missing-child-trace-event"
        )

    def test_child_anchor_reports_missing_parent_model_event_as_relation_diagnostic(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, _parent_event_id, child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="delegated missing parent",
            )
            with closing(connect_database(database_path(app_home))) as connection:
                source_event = SQLiteEventStore(connection).append(
                    event_type="kernel.test.relation_source",
                    actor_id="test-user",
                    source="test",
                    payload={},
                )
                SQLiteRelationStore(connection).create_relation(
                    relation_id="missing-parent-delegated-model-relation",
                    relation_type=(CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE),
                    participants=(
                        RelationParticipant(
                            role="parent_model_invocation_event",
                            target_type=RelationTargetType.EVENT,
                            target_id="missing-parent-model-event",
                            position=1,
                        ),
                        RelationParticipant(
                            role="child_model_inference_trace_event",
                            target_type=RelationTargetType.EVENT,
                            target_id=child_trace_event_id,
                            position=2,
                        ),
                    ),
                    source_event_id=source_event.id,
                )

            result = inspect_delegated_model_inference_trace_parent_links(
                home=app_home,
                trace_event_id=child_trace_event_id,
            )

        missing_parent = next(
            relation
            for relation in result.relations
            if relation.relation_id == "missing-parent-delegated-model-relation"
        )
        self.assertEqual(
            missing_parent.relation_error,
            "parent model invocation event not found",
        )
        self.assertFalse(missing_parent.parent_model_invocation_event.found)
        self.assertEqual(
            missing_parent.parent_model_invocation_event_id,
            "missing-parent-model-event",
        )

    def test_relations_report_invalid_endpoint_events_as_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, parent_event_id, child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="delegated invalid event endpoints",
            )
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteEventStore(connection)
                invalid_parent = store.append(
                    event_type="kernel.test.not_model_invocation",
                    actor_id="test-user",
                    source="test",
                    payload={},
                )
                invalid_child = store.append(
                    event_type="kernel.test.not_capability_trace",
                    actor_id="test-user",
                    source="test",
                    payload={},
                )
                child_anchor_source = store.append(
                    event_type="kernel.test.relation_source",
                    actor_id="test-user",
                    source="test",
                    payload={},
                )
                parent_anchor_source = store.append(
                    event_type="kernel.test.relation_source",
                    actor_id="test-user",
                    source="test",
                    payload={},
                )
                SQLiteRelationStore(connection).create_relation(
                    relation_id="invalid-parent-delegated-model-relation",
                    relation_type=(CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE),
                    participants=(
                        RelationParticipant(
                            role="parent_model_invocation_event",
                            target_type=RelationTargetType.EVENT,
                            target_id=invalid_parent.id,
                            position=1,
                        ),
                        RelationParticipant(
                            role="child_model_inference_trace_event",
                            target_type=RelationTargetType.EVENT,
                            target_id=child_trace_event_id,
                            position=2,
                        ),
                    ),
                    source_event_id=child_anchor_source.id,
                )
                SQLiteRelationStore(connection).create_relation(
                    relation_id="invalid-child-delegated-model-relation",
                    relation_type=(CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE),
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
                            target_id=invalid_child.id,
                            position=2,
                        ),
                    ),
                    source_event_id=parent_anchor_source.id,
                )

            child_anchor = inspect_delegated_model_inference_trace_parent_links(
                home=app_home,
                trace_event_id=child_trace_event_id,
            )
            invalid_child_anchor = inspect_delegated_model_inference_trace_parent_links(
                home=app_home,
                trace_event_id=invalid_child.id,
            )

        invalid_parent_relation = next(
            relation
            for relation in child_anchor.relations
            if relation.relation_id == "invalid-parent-delegated-model-relation"
        )
        invalid_child_relation = next(
            relation
            for relation in invalid_child_anchor.relations
            if relation.relation_id == "invalid-child-delegated-model-relation"
        )
        self.assertEqual(
            invalid_parent_relation.relation_error,
            "parent model invocation event invalid",
        )
        self.assertEqual(
            invalid_parent_relation.parent_model_invocation_event.event_error,
            "terminal event type unsupported",
        )
        self.assertEqual(invalid_child_relation.relation_error, "child trace event invalid")
        self.assertEqual(
            invalid_child_relation.child_trace_event.event_error,
            "trace event type unsupported",
        )

    def test_delegated_model_inference_inspection_is_metadata_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, parent_event_id, child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="secret-token-123",
            )

            parent_result = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                model_invocation_event_id=parent_event_id,
            )
            child_result = inspect_delegated_model_inference_trace_parent_links(
                home=app_home,
                trace_event_id=child_trace_event_id,
            )

        parent_payload = repr(asdict(parent_result))
        child_payload = repr(asdict(child_result))
        for payload in (parent_payload, child_payload):
            self.assertNotIn("secret-token-123", payload)
            self.assertNotIn("deterministic: secret-token-123", payload)
            self.assertNotIn("delegated:", payload)
            self.assertNotIn("response_envelope", payload)
            self.assertNotIn("request_envelope", payload)
            self.assertNotIn("provider_trace", payload)

    def test_missing_database_returns_bounded_error_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / "missing-home"

            parent_result = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                model_invocation_event_id="missing-parent-event",
            )
            child_result = inspect_delegated_model_inference_trace_parent_links(
                home=app_home,
                trace_event_id="missing-child-trace-event",
            )

        self.assertEqual(parent_result.database_error, "database missing")
        self.assertEqual(parent_result.relation_count, 0)
        self.assertFalse(parent_result.model_invocation_event.found)
        self.assertEqual(child_result.database_error, "database missing")
        self.assertEqual(child_result.relation_count, 0)
        self.assertFalse(child_result.trace_event.found)
        self.assertFalse(database_path(app_home).exists())


if __name__ == "__main__":
    unittest.main()
