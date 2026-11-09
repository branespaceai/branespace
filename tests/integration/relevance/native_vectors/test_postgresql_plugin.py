"""Actual plugin planning, online preparation, worker and HTTP query on PostgreSQL."""

import os
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.data_layer.postgresql.models import native_vector_provisioning as native
from branespace.data_layer.postgresql.models.native_vector_layout import INDEX_CAPABILITY
from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)
from tests.integration.relevance.runtime import test_selected_planner as planner
from tests.integration.relevance.runtime.test_selected_retrieval import SelectedRetrievalContract


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "Disposable PostgreSQL required."
)
class PostgreSQLNativePluginTests(NativePostgreSQLVectorFixture, unittest.TestCase):
    arrange = SelectedRetrievalContract.arrange
    message = SelectedRetrievalContract.message
    route = SelectedRetrievalContract.route
    authorize = SelectedRetrievalContract.authorize
    finish = SelectedRetrievalContract.finish
    conversation = SelectedRetrievalContract.conversation
    prepare_index = SelectedRetrievalContract.prepare_index
    bind_client = SelectedRetrievalContract.bind_client
    authorize_query = SelectedRetrievalContract.authorize_query
    query = SelectedRetrievalContract.query
    query_facts = SelectedRetrievalContract.query_facts
    require_maintenance = planner.SelectedPlannerContract.require_maintenance
    complete = planner.SelectedPlannerContract.complete

    def setUp(self):
        super().setUp()
        self.storage = self.provider

    def prepare(self):
        planner.SelectedPlannerContract.prepare(self, native_vector_layouts=self.provisioner)

    def test_configured_model_automatically_prepares_publishes_and_queries_native_index(self):
        self.prepare_index()
        self.authorize_query()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            route = self.maintenance_authorization.source_coordinate.maintenance_route_digest(
                self.maintenance_authorization.sealed_route
            )
            parent = session.relevance_projections.get_promoted_for_route(route)
            self.assertEqual(
                parent.ranking_descriptor.index_kind_id, "postgresql.hnsw.float32.cosine.v1"
            )
            self.assertEqual(
                parent.ranking_descriptor.algorithm_id,
                "relevance.local_vector.hybrid_native_hnsw.v1",
            )
            self.assertEqual(session.message_vectors.count(job_id=parent.job_id), 2)
            store_type = type(session.message_vectors)
        calls = []
        native_search = store_type.search_native

        def observe(store, request):
            calls.append(request)
            return native_search(store, request)

        with patch.object(store_type, "search_native", observe):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.target, response.text)
        self.assertTrue(calls, "HTTP relevance did not use native nomination")
        self.assertTrue(all(item.generation.job_id == parent.job_id for item in calls))
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        steps = self.steps(parent)
        self.assertEqual({s["step"] for s in steps}, {"table", "grant", "index"})
        self.assertTrue(all(s["completion_event_id"] for s in steps))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            require_runtime_privileges(session._connection, self.runtime)

    def test_model_outside_native_dimensions_refuses_before_embedding_or_ddl(self):
        self.prepare()
        authorization = self.authorize()
        with self.storage.session(readonly=True) as session:
            store_type = type(session.message_vectors)
        with (
            patch.object(
                store_type,
                "native_index_capabilities",
                return_value=(replace(INDEX_CAPABILITY, maximum_dimensions=1),),
            ),
            patch.object(native, "execute_ddl", side_effect=AssertionError("DDL entered")),
            self.assertRaisesRegex(RelevanceHostProjectionMaintenanceUnavailable, "incompatible"),
        ):
            self.complete(authorization)
        self.assertFalse(self.call_log.exists())

    def test_lost_index_acknowledgement_resumes_without_repeating_ddl_or_embedding(self):
        self.prepare()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        execute = native.execute_ddl
        entered = []

        def lose(connection, statement):
            execute(connection, statement)
            if statement.as_string(connection).startswith("CREATE INDEX"):
                entered.append(True)
                raise TimeoutError("synthetic lost index acknowledgement")

        with patch.object(native, "execute_ddl", side_effect=lose):
            for _ in range(6):
                outcome = service.run_once()
                if entered:
                    break
            else:
                self.fail("native index creation was not reached")
        self.assertEqual(entered, [True])
        self.assertEqual(str(outcome.state), "outcome_unknown")
        with patch.object(native, "execute_ddl", side_effect=AssertionError("DDL repeated")):
            self.finish(service, authorization)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
