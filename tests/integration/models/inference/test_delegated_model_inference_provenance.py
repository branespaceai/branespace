from __future__ import annotations

import unittest
from contextlib import contextmanager
from threading import Event as ThreadEvent
from threading import Thread
from unittest.mock import Mock

from branespace.app.services.agents.conversations.messages.storage import registry_for
from branespace.app.services.models.inference.binding_inspection import (
    inspect_model_inference_downstream_binding,
)
from branespace.app.services.models.inference.bindings import (
    ModelInferenceDownstreamProviderRequirementDeclaration,
)
from branespace.app.services.models.inference.invocation_event_queries import (
    inspect_delegated_model_inference_trace_parent_links,
    inspect_model_invocation_delegated_model_inference_links,
    read_model_invocation_terminal_event_after,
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
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    MODEL_PROVIDER_ID,
)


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

        def uncertain_catalog_read(**values):
            self.provider.runtime_catalog_facts(**values)
            raise TransactionOutcomeUnknownError("fixture-private-diagnostic")

        provider = Mock(wraps=self.provider)
        provider.runtime_catalog_facts.side_effect = uncertain_catalog_read
        binding = self.binding(provider=provider)
        provider.runtime_catalog_facts.assert_called_once()
        self.assertEqual(binding.database_error, "Model binding storage is unavailable.")
        self.assertFalse(binding.binding_available)
        self.assertIsNone(binding.binding_context)
        self.assertEqual(binding.bindings, ())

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


class SQLiteSelectedModelInspectionTests(SelectedModelInspectionContract, SQLiteProvenanceFixture):
    pass


class PostgreSQLSelectedModelInspectionTests(
    SelectedModelInspectionContract, PostgreSQLProvenanceFixture
):
    pass


if __name__ == "__main__":
    unittest.main()
