from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event as ThreadEvent
from threading import Thread

from branespace.app.services.agents.conversations.messages.storage import registry_for
from branespace.app.services.models.inference.binding_inspection import (
    inspect_model_inference_downstream_binding,
)
from branespace.app.services.models.inference.bindings import (
    ModelInferenceDownstreamProviderRequirementDeclaration,
)
from branespace.app.services.models.inference.contracts import (
    CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.app.services.models.inference.invocation_event_queries import (
    inspect_delegated_model_inference_trace_parent_links,
    inspect_model_invocation_delegated_model_inference_links,
    read_model_invocation_terminal_event_after,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.models.inference.test_model_inference_delegation_traces import (
    SelectedCompositeDelegationContract,
)
from tests.support.conversations.selected import (
    PostgreSQLProvenanceFixture,
    SessionIntercept,
    SQLiteProvenanceFixture,
)
from tests.support.models.inference_invocations import (
    create_model_provenance_relation,
    delegated_model_relation_fixture,
)
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
)
from tests.support.substrate.home import sqlite_storage_provider


class DelegatedModelInferenceProvenanceTests(unittest.TestCase):
    def test_valid_link_has_distinct_parent_and_child_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, parent_event_id, child_trace_event_id = delegated_model_relation_fixture(
                Path(tmpdir),
                request_text="valid delegated provenance",
            )

            parent_result = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                storage_provider=sqlite_storage_provider(app_home),
                model_invocation_event_id=parent_event_id,
            )
            child_result = inspect_delegated_model_inference_trace_parent_links(
                home=app_home,
                storage_provider=sqlite_storage_provider(app_home),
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
                storage_provider=sqlite_storage_provider(app_home),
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
                storage_provider=sqlite_storage_provider(app_home),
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
                    storage_provider=sqlite_storage_provider(app_home),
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
        create_model_provenance_relation(
            connection,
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
        )
    return child_trace_event.id


class SelectedModelInspectionContract:
    configure = SelectedCompositeDelegationContract.configure
    invoke = SelectedCompositeDelegationContract.invoke
    evidence = SelectedCompositeDelegationContract.evidence

    def prepare_inspection(self):
        self.configure()
        traced = self.invoke()
        self.assertEqual(traced.invocation_result.invocation_state, "succeeded", traced)
        terminals, relations, events = self.evidence(traced)
        self.traced = traced
        self.parent = terminals[0]
        self.relation = relations[0]
        self.child_id = next(
            participant.target_id
            for participant in self.relation.participants
            if participant.role == "child_model_inference_trace_event"
        )
        return events

    def inspect_parent(self, *, provider=None):
        return inspect_model_invocation_delegated_model_inference_links(
            home=self.home,
            storage_provider=provider or self.provider,
            model_invocation_event_id=self.parent.id,
        )

    def inspect_child(self, *, provider=None):
        return inspect_delegated_model_inference_trace_parent_links(
            home=self.home,
            storage_provider=provider or self.provider,
            trace_event_id=self.child_id,
        )

    def binding(self, *, provider=None, **values):
        return inspect_model_inference_downstream_binding(
            home=self.home,
            storage_provider=provider or self.provider,
            primary_provider_id=MODEL_PROVIDER_ID,
            downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
            plugin_source_roots=(self.plugins,),
            **values,
        )

    def test_actual_composite_binding_and_both_provenance_directions(self):
        before = self.prepare_inspection()
        binding = self.binding()
        self.assertIsNone(binding.database_error, binding)
        self.assertEqual(binding.plan_state, "ready")
        self.assertEqual(binding.primary.selected_provider_id, MODEL_PROVIDER_ID)
        self.assertEqual(binding.downstream.selected_provider_id, DOWNSTREAM_MODEL_PROVIDER_ID)
        for result in (self.inspect_parent(), self.inspect_child()):
            self.assertIsNone(result.database_error, result)
            self.assertEqual(result.relation_count, 1)
            relation = result.relations[0]
            self.assertIsNone(relation.relation_error)
            self.assertEqual(relation.relation_id, self.relation.id)
            self.assertEqual(relation.parent_model_invocation_event_id, self.parent.id)
            self.assertEqual(relation.child_model_inference_trace_event_id, self.child_id)
            self.assertLess(
                relation.delegation_intent_event.sequence, relation.child_trace_event.sequence
            )
            self.assertLess(
                relation.child_trace_event.sequence, relation.parent_model_invocation_event.sequence
            )
            self.assertNotIn("private composite input", repr(result))
        terminal = read_model_invocation_terminal_event_after(
            storage_provider=self.provider,
            invocation_id=self.parent.payload["invocation_id"],
            after_sequence=0,
        )
        self.assertEqual(terminal.event_id, self.parent.id)
        self.assertEqual(self.evidence(self.traced)[2], before)
        self.assertEqual(self.primary_calls.read_text(), "called\n")
        self.assertEqual(self.child_calls.read_text(), "called\n")

    def test_one_native_snapshot_retains_each_anchor_during_concurrent_write(self):
        self.prepare_inspection()
        for inspect, anchor in (
            (self.inspect_parent, self.parent.id),
            (self.inspect_child, self.child_id),
        ):
            before = inspect().relation_count
            ready = ThreadEvent()
            failures = []

            def write(ready=ready, failures=failures):
                try:
                    with self.provider.session() as session, session.transaction() as scope:
                        session.require_participants(scope)
                        registry_for(session).create_relation_in_current_transaction(
                            scope=scope,
                            relation_type=self.relation.relation_type,
                            participants=self.relation.participants,
                            actor_id=None,
                        )
                        ready.set()
                except Exception as error:
                    failures.append(type(error).__name__)
                    ready.set()

            writer = Thread(target=write, daemon=True)

            def configure(session, index, readonly, *, anchor=anchor, writer=writer, ready=ready):
                original = session.events.get_event

                def read(event_id):
                    result = original(event_id)
                    if event_id == anchor and writer.ident is None:
                        writer.start()
                        self.assertTrue(ready.wait(5), "native writer did not reach commit")
                    return result

                session.events.get_event = read

            intercepted = SessionIntercept(self.provider, configure)
            try:
                result = inspect(provider=intercepted)
            finally:
                if writer.ident is not None:
                    writer.join(8)
            self.assertFalse(writer.is_alive())
            self.assertEqual(failures, [])
            self.assertIsNone(result.database_error, result)
            self.assertEqual(result.relation_count, before)
            self.assertEqual(intercepted.sessions, [True])
            self.assertEqual(inspect().relation_count, before + 1)

    def test_canonical_relation_substitution_withholds_both_directions(self):
        self.prepare_inspection()

        def configure(session, index, readonly):
            original = session.events.get_event

            def read(event_id):
                event = original(event_id)
                if event_id == self.relation.source_event_id:
                    return replace(event, payload={**event.payload, "relation_id": "forged"})
                return event

            session.events.get_event = read

        for inspect in (self.inspect_parent, self.inspect_child):
            result = inspect(provider=SessionIntercept(self.provider, configure))
            self.assertEqual(result.database_error, "Model invocation storage is unavailable.")
            self.assertEqual(result.relations, ())
            self.assertNotIn("forged", repr(result))
        self.assertFalse(
            self.inspect_parent(
                provider=SessionIntercept(self.provider, configure)
            ).model_invocation_event.found
        )
        self.assertFalse(
            self.inspect_child(
                provider=SessionIntercept(self.provider, configure)
            ).trace_event.found
        )

    def test_uncertain_read_cleanup_withholds_metadata_and_terminal_result(self):
        self.prepare_inspection()

        def configure(session, index, readonly):
            original = session.read_snapshot

            @contextmanager
            def snapshot():
                with original():
                    yield
                raise TransactionOutcomeUnknownError("fixture-private-diagnostic")

            session.read_snapshot = snapshot

        for inspect in (self.inspect_parent, self.inspect_child):
            result = inspect(provider=SessionIntercept(self.provider, configure))
            self.assertEqual(result.database_error, "Model invocation storage is unavailable.")
            self.assertEqual(result.relations, ())
            self.assertNotIn("fixture-private-diagnostic", repr(result))
        with self.assertRaisesRegex(EventReadError, "Model invocation storage is unavailable"):
            read_model_invocation_terminal_event_after(
                storage_provider=SessionIntercept(self.provider, configure),
                invocation_id=self.parent.payload["invocation_id"],
                after_sequence=0,
            )
        binding = self.binding(provider=RuntimeReadIntercept(self.provider, configure))
        self.assertEqual(binding.database_error, "Model binding storage is unavailable.")
        self.assertFalse(binding.binding_available)
        self.assertIsNone(binding.binding_context)
        self.assertEqual(binding.bindings, ())

    def test_invalid_projection_shape_returns_a_bounded_read_error(self):
        self.prepare_inspection()

        def configure(session, index, readonly):
            original = session.relations.list_relations_for_target_by_types

            def read(**values):
                original(**values)
                raise BraneValidationError("fixture-invalid-participant")

            session.relations.list_relations_for_target_by_types = read

        for inspect in (self.inspect_parent, self.inspect_child):
            result = inspect(provider=SessionIntercept(self.provider, configure))
            self.assertEqual(result.database_error, "Model invocation storage is unavailable.")
            self.assertEqual(result.relations, ())
            self.assertNotIn("fixture-invalid-participant", repr(result))

    def test_malformed_relation_shape_does_not_traverse_peer_events(self):
        self.prepare_inspection()
        with self.provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            malformed = registry_for(session).create_relation_in_current_transaction(
                scope=scope,
                relation_type=self.relation.relation_type,
                actor_id=None,
                participants=(
                    self.relation.participants[0],
                    RelationParticipant(
                        "wrong_child_role", RelationTargetType.EVENT, "untrusted-child", 2
                    ),
                    RelationParticipant(
                        "delegation_intent_event", RelationTargetType.EVENT, "untrusted-intent", 3
                    ),
                ),
            )
        read_ids = []

        def configure(session, index, readonly):
            original = session.events.get_event

            def read(event_id):
                read_ids.append(event_id)
                return original(event_id)

            session.events.get_event = read

        result = self.inspect_parent(provider=SessionIntercept(self.provider, configure))
        self.assertIsNone(result.database_error, result)
        entry = next(
            relation for relation in result.relations if relation.relation_id == malformed.id
        )
        self.assertEqual(
            entry.relation_error, "child model inference trace event participant missing"
        )
        self.assertIsNone(entry.child_model_inference_trace_event_id)
        self.assertIsNone(entry.delegation_intent_event_id)
        self.assertNotIn("untrusted-child", read_ids)
        self.assertNotIn("untrusted-intent", read_ids)

    def test_terminal_lookup_filters_exact_invocation_sequence_source_and_state(self):
        self.prepare_inspection()
        invocation_id = self.parent.payload["invocation_id"]
        with self.provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            for number in range(120):
                session.events.append(
                    event_type=self.parent.event_type,
                    actor_id=self.parent.actor_id,
                    source=self.parent.source,
                    payload={**self.parent.payload, "invocation_id": f"other-{number}"},
                )
            session.events.append(
                event_type=self.parent.event_type,
                actor_id=self.parent.actor_id,
                source="unsupported-source",
                payload=self.parent.payload,
            )
            mismatch = session.events.append(
                event_type="kernel.model.invocation.failed",
                actor_id=self.parent.actor_id,
                source=self.parent.source,
                payload=self.parent.payload,
            )
        found = read_model_invocation_terminal_event_after(
            storage_provider=self.provider,
            invocation_id=invocation_id,
            after_sequence=0,
        )
        self.assertEqual(found.event_id, self.parent.id)
        self.assertIsNone(
            read_model_invocation_terminal_event_after(
                storage_provider=self.provider,
                invocation_id=invocation_id,
                after_sequence=self.parent.sequence,
            )
        )
        self.assertIsNone(
            read_model_invocation_terminal_event_after(
                storage_provider=self.provider,
                invocation_id="unrelated",
                after_sequence=0,
            )
        )
        invalid = inspect_model_invocation_delegated_model_inference_links(
            home=self.home,
            storage_provider=self.provider,
            model_invocation_event_id=mismatch.id,
        )
        self.assertIsNone(invalid.database_error)
        self.assertEqual(
            invalid.model_invocation_event.event_error, "terminal event payload invalid"
        )

    def test_relation_type_is_filtered_before_the_bounded_result_limit(self):
        self.prepare_inspection()
        with self.provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            registry = registry_for(session)
            for relation_type in ("test.unrelated_model_link", self.relation.relation_type):
                for _ in range(105):
                    registry.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=relation_type,
                        actor_id=None,
                        participants=self.relation.participants,
                    )
        for result in (self.inspect_parent(), self.inspect_child()):
            self.assertIsNone(result.database_error, result)
            self.assertEqual(result.relation_count, 100)
            self.assertTrue(
                all(
                    relation.relation_type == self.relation.relation_type
                    for relation in result.relations
                )
            )
            coordinates = [
                (relation.created_at, relation.relation_id) for relation in result.relations
            ]
            self.assertEqual(coordinates, sorted(coordinates))

    def test_caller_requirement_rejection_needs_no_runtime_or_storage_access(self):
        self.configure()

        class Unavailable:
            def runtime_session(self, **values):
                raise AssertionError("caller cannot authorize loading")

        result = self.binding(
            provider=Unavailable(),
            downstream_requirement_declarations=(
                ModelInferenceDownstreamProviderRequirementDeclaration(
                    primary_provider_id=MODEL_PROVIDER_ID,
                ),
            ),
        )
        self.assertEqual(result.plan_state, "blocked")
        self.assertFalse(result.binding_available)
        self.assertIsNone(result.binding_context)
        self.assertFalse(self.primary_calls.exists())
        self.assertFalse(self.child_calls.exists())


class RuntimeReadIntercept(SessionIntercept):
    @contextmanager
    def runtime_session(self, *, readonly=False):
        self.sessions.append(readonly)
        with self.provider.runtime_session(readonly=readonly) as session:
            self.configure(session, len(self.sessions), readonly)
            yield session

    def preparation_reader(self):
        return self.provider.preparation_reader()


class SQLiteSelectedModelInspectionTests(SelectedModelInspectionContract, SQLiteProvenanceFixture):
    pass


class PostgreSQLSelectedModelInspectionTests(
    SelectedModelInspectionContract, PostgreSQLProvenanceFixture
):
    pass


if __name__ == "__main__":
    unittest.main()
