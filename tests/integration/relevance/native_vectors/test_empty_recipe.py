"""Actual empty-source publication, later material and retained uncertainty."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.relevance.maintenance import worker_protocol
from branespace.app.services.relevance.query.local_execution import (
    resolve_host_local_query_projection,
)
from branespace.app.services.relevance.query.preparation_values import _LaneUnavailable
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorIndexCapability,
    NativeVectorLayoutPreconditionUnavailable,
)
from tests.integration.relevance.custody import test_selected_sources as sources
from tests.integration.relevance.runtime import test_selected_planner as planner
from tests.integration.relevance.runtime import test_selected_retrieval as retrieval
from tests.integration.relevance.runtime import test_selected_worker as worker
from tests.integration.relevance.runtime import test_selected_worker_reporting as reporting


class EmptyRecipeContract:
    arrange = planner.SelectedPlannerContract.arrange
    message = planner.SelectedPlannerContract.message
    route = planner.SelectedPlannerContract.route
    authorize = planner.SelectedPlannerContract.authorize
    conversation = sources.SelectedSourcesContract.conversation
    mutate = sources.SelectedSourcesContract.mutate
    bind_client = retrieval.SelectedRetrievalContract.bind_client
    authorize_query = retrieval.SelectedRetrievalContract.authorize_query
    query = retrieval.SelectedRetrievalContract.query
    restart = reporting.SelectedWorkerReportingContract.restart
    failure = reporting.SelectedWorkerReportingContract.failure

    def prepare_empty(self):
        # The existing planner fixture normally adds one message while setting
        # up its provider. Omit only that fixture input; prove actual source zero.
        with patch.object(self, "message") as fixture_input:
            planner.SelectedPlannerContract.prepare(
                self,
                text_only_source=True,
                native_vector_layouts=getattr(self, "provisioner", None),
            )
        fixture_input.assert_called_once_with(self.focus, text="Synthetic private planner input")
        self.assertEqual(self.source_facts(), ((0, 0), 0))
        self.authorization = self.authorize()
        self.service = self.composition.maintenance_runtime.service
        self.bind_client()

    def source_facts(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.relevance_messages.current_revision(), session.relevance_messages.count()

    def model_calls(self):
        return self.call_log.read_text().splitlines() if self.call_log.exists() else []

    def fresh_authorization(self):
        (source,), records = self.planner.source_catalogs()
        return self.planner.prepare_authorization_route(
            source=source,
            records=records.get(source.source_plugin_id, ()),
            generation=None,
        )

    def promoted(self):
        authorization = self.fresh_authorization()
        route = authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_promoted_for_route(route)
            self.assertIsNotNone(record)
            self.assertEqual(str(record.readiness_state), "ready")
            self.assertEqual(str(record.checkpoint.coverage), "complete")
            publication = session.relevance_generations.get(job_id=record.job_id)
            self.assertEqual(str(publication.state), "ready")
            self.assertEqual(
                publication.indexed_through_revision, record.checkpoint.indexed_through_revision
            )
            count = session.message_vectors.count(job_id=record.job_id)
            journal = session.relevance_journal.list_page(job_id=record.job_id)
        return record, count, journal

    def settle(self):
        states = []
        for _ in range(12):
            attempt = self.service.run_once()
            states.append(str(attempt.state))
            self.assertNotIn(str(attempt.state), ("retry", "outcome_unknown"), attempt)
            if str(attempt.state) == "idle":
                break
        else:
            self.fail("empty-source transition did not settle in 12 worker steps")
        self.assertIn("promoted", states)
        return self.promoted()

    def readiness(self):
        # Query readiness has its own real current-generation and authority
        # resolver. A public conversation query additionally needs focus text;
        # this does not invent query material for a never-populated source.
        authorization = self.fresh_authorization()
        discovered = SimpleNamespace(
            scope_facts=SimpleNamespace(
                host_source_coordinate=authorization.source_coordinate,
            )
        )
        return resolve_host_local_query_projection(
            discovered=discovered,
            sealed_route=authorization.sealed_route,
            resolver=self.resolver.resolve_query_binding,
            storage=self.service._storage,
        )

    def test_empty_recipe_defers_synthetic_native_prerequisite_until_first_material(self):
        # Real selected worker/storage, with an explicit inert test profile.
        # Actual native provisioning and catalogs remain a separate engine gate.
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            vector_store = type(session.message_vectors)
        original = vector_store.native_index_capabilities
        capability = NativeVectorIndexCapability(
            "synthetic.hnsw.v1",
            "sha256:" + "a" * 64,
            "hnsw",
            "float32",
            "cosine",
            "unit_l2",
            1,
            2000,
        )
        provisions = []

        def capabilities(store):
            original(store)  # Retain the adapter's ordinary readable-phase check.
            return (capability,)

        def refuse(request):
            provisions.append(request)
            raise NativeVectorLayoutPreconditionUnavailable()

        self.provisioner = SimpleNamespace(
            prepare_message_layout=refuse, build_message_index=refuse
        )
        with patch.object(vector_store, "native_index_capabilities", capabilities):
            self.prepare_empty()
            self.assertEqual(self.service.reconcile().created, 1)
            empty, count, _ = self.settle()
            self.assertEqual(count, 0)
            self.assertEqual(provisions, [])
            self.assertEqual(self.model_calls(), [])
            self.assertEqual(self.readiness().promoted_record, empty)
            self.message(self.focus, text="First material requires the selected native profile")
            self.assertEqual(self.source_facts()[1], 1)
            self.assertEqual(self.service.reconcile().created, 1)
            attempt = self.service.run_once()
            self.assertEqual(str(attempt.state), "retry")
            self.assertEqual(
                attempt.reason_code, "relevance.maintenance.native_layout_precondition_unavailable"
            )
            self.assertEqual(len(provisions), 1)
            self.assertEqual(self.model_calls(), [])
            record = self.service.read_recovery_record(attempt.job_id)
            self.assertEqual(record.base_generation.job_id, empty.job_id)
            self.assertEqual(
                record.ranking_descriptor.algorithm_id,
                "relevance.local_vector.hybrid_native_hnsw.v1",
            )
            self.assertIsNone(record.inflight_operation)
            failure = self.failure(record)
            self.assertEqual(failure.diagnostic_code, "resource_unavailable")
            self.assertEqual(failure.outcome, "failed")
            with self.assertRaises(_LaneUnavailable):
                self.readiness()

    def test_empty_completion_restart_then_first_material_uses_zero_base(self):
        self.prepare_empty()
        self.assertEqual(self.service.reconcile().created, 1)
        empty, count, journal = self.settle()
        self.assertEqual(count, 0)
        self.assertEqual(
            empty.ranking_descriptor.algorithm_id, "relevance.local_vector.hybrid_exact.v1"
        )
        self.assertEqual([str(row.operation.operation_kind) for row in journal], ["finalize"])
        self.assertTrue(
            all(
                str(row.state) == "completed" and not row.embedding_was_dispatched
                for row in journal
            )
        )
        self.assertEqual(self.model_calls(), [])
        self.assertEqual(self.readiness().promoted_record, empty)
        self.service = self.restart(self.service)
        self.assertEqual(self.service.reconcile().created, 0)
        self.assertEqual(str(self.service.run_once().state), "idle")
        self.assertEqual(self.readiness().promoted_record, empty)
        self.assertEqual(self.model_calls(), [])

        self.message(self.focus, text="First eligible source material")
        revision, eligible = self.source_facts()
        self.assertGreater(revision[0], 0)
        self.assertEqual(eligible, 1)
        self.assertEqual(self.service.reconcile().created, 1)
        with self.assertRaises(_LaneUnavailable):
            self.readiness()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            generation_store = type(session.relevance_generations)
        inherit, inheritances = generation_store.inherit_base, []

        def observed_inheritance(store, **values):
            receipt = inherit(store, **values)
            inheritances.append(receipt)
            return receipt

        with patch.object(generation_store, "inherit_base", observed_inheritance):
            populated, count, journal = self.settle()
        self.assertEqual(count, 1)
        self.assertEqual(populated.base_generation.job_id, empty.job_id)
        self.assertGreater(
            populated.authorization.target_generation.generation,
            empty.authorization.target_generation.generation,
        )
        self.assertEqual(
            {str(row.operation.operation_kind) for row in journal}, {"seed", "apply", "finalize"}
        )
        seed = next(row for row in journal if str(row.operation.operation_kind) == "seed")
        self.assertEqual(
            seed.operation.base_generation_digest, empty.as_promoted_base_generation().digest
        )
        self.assertEqual(seed.operation.through_revision, 0)
        self.assertFalse(seed.embedding_was_dispatched)
        self.assertEqual(len(inheritances), 1)
        self.assertEqual(inheritances[0].inherited_count, 0)
        self.assertEqual(inheritances[0].target_job_id, populated.job_id)
        self.assertEqual(inheritances[0].operation_id, seed.operation.operation_id)
        self.assertEqual(self.model_calls(), ["called"])
        self.authorize_query()
        response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["results"], [])
        self.assertEqual(self.readiness().promoted_record, populated)

        target, _ = self.message(self.conversation(), text="Related target material")
        self.assertEqual(self.service.reconcile().created, 1)
        self.settle()
        response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(target, response.text)

    def test_archived_nonzero_history_finishes_tombstones_and_restore_is_fresh(self):
        self.prepare_empty()
        self.message(self.focus, text="Previously indexed source")
        self.assertEqual(self.service.reconcile().created, 1)
        populated, count, previous_journal = self.settle()
        self.assertEqual(count, 1)
        calls = self.model_calls()
        before = self.source_facts()[0]
        self.mutate(self.focus, "archive")
        archived, eligible = self.source_facts()
        self.assertGreater(archived[0], before[0])
        self.assertEqual(eligible, 0)
        self.assertEqual(self.service.reconcile().created, 1)
        empty, count, journal = self.settle()
        self.assertEqual(count, 0)
        self.assertEqual(empty.checkpoint.indexed_through_revision, archived[0])
        self.assertEqual(empty.base_generation.job_id, populated.job_id)
        self.assertEqual(
            {str(row.operation.operation_kind) for row in journal}, {"seed", "apply", "finalize"}
        )
        self.assertTrue(all(not row.embedding_was_dispatched for row in journal))
        self.assertEqual(self.model_calls(), calls)
        self.assertEqual(self.readiness().promoted_record, empty)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.relevance_journal.list_page(job_id=populated.job_id), previous_journal
            )
        self.service = self.restart(self.service)
        self.assertEqual(self.service.reconcile().created, 0)
        self.assertEqual(str(self.service.run_once().state), "idle")
        self.mutate(self.focus, "restore")
        restored, eligible = self.source_facts()
        self.assertGreater(restored[0], archived[0])
        self.assertEqual(eligible, 1)
        self.assertEqual(self.service.reconcile().created, 1)
        final, count, _ = self.settle()
        self.assertEqual(count, 1)
        self.assertEqual(final.base_generation.job_id, empty.job_id)
        self.assertEqual(final.checkpoint.indexed_through_revision, restored[0])
        self.authorize_query()
        response = self.query()
        self.assertEqual(response.status_code, 200, response.text)

    def test_archive_and_restart_preserve_real_unresolved_model_operation(self):
        self.prepare_empty()
        self.message(self.focus, text="Material with an uncertain model response")
        self.assertEqual(self.service.reconcile().created, 1)
        invoke = worker_protocol._invoke_presealed_model_embedding
        entered = []

        def lose_response(**values):
            result = invoke(**values)
            entered.append(result)
            raise RuntimeError("Synthetic lost model response after actual invocation")

        with patch.object(worker_protocol, "_invoke_presealed_model_embedding", lose_response):
            attempt = self.service.run_once()
        self.assertEqual(len(entered), 1)
        self.assertEqual(str(attempt.state), "retry")
        self.assertEqual(str(self.service.run_once().state), "outcome_unknown")
        frozen = self.service.read_recovery_record(attempt.job_id)
        failure = self.failure(frozen)
        self.assertEqual(failure.outcome, "outcome_unknown")
        calls = self.model_calls()
        self.assertEqual(calls, ["called"])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            original_journal = session.relevance_journal.list_page(job_id=frozen.job_id)
        self.assertEqual([str(row.state) for row in original_journal], ["effect_unresolved"])
        self.mutate(self.focus, "archive")
        self.assertEqual(self.source_facts()[1], 0)
        self.service = self.restart(self.service)
        for _ in range(2):
            reconciled = self.service.reconcile()
            self.assertEqual(reconciled.created, 0)
            self.assertGreaterEqual(reconciled.unavailable, 1)
            self.assertEqual(str(self.service.run_once().state), "idle")
            with self.assertRaises(_LaneUnavailable):
                self.readiness()
        current = self.service.read_recovery_record(frozen.job_id)
        self.assertEqual(current.inflight_operation, frozen.inflight_operation)
        self.assertEqual(str(current.lifecycle_state), "outcome_unknown")
        self.assertEqual(self.failure(current).failure_id, failure.failure_id)
        self.assertEqual(self.failure(current).outcome, "outcome_unknown")
        self.assertEqual(self.model_calls(), calls)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.relevance_journal.list_page(job_id=frozen.job_id), original_journal
            )


class SQLiteEmptyRecipeTests(EmptyRecipeContract, unittest.TestCase):
    setUp = worker.SQLiteSelectedWorkerTests.setUp
