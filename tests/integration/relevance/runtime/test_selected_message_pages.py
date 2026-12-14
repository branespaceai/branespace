"""Actual indexed message pages retain selected Core custody and score evidence."""

import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.spatial_semantic_neighborhoods.relevance import (
    AppRelevanceMessageNeighborhoodEndpoint,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.relevance.custody import test_selected_sources as sources
from tests.integration.relevance.federation.test_http import AUTHORIZATION, _route_app
from tests.integration.relevance.runtime import test_selected_retrieval as retrieval
from tests.integration.relevance.storage.content_reads import no_content_reads
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

API = "/api/v1/spatial-semantic-neighborhoods/paged-query"


class SelectedMessagePagesContract:
    arrange = retrieval.SelectedRetrievalContract.arrange
    message = retrieval.SelectedRetrievalContract.message
    prepare = retrieval.SelectedRetrievalContract.prepare
    route = retrieval.SelectedRetrievalContract.route
    authorize = retrieval.SelectedRetrievalContract.authorize
    finish = retrieval.SelectedRetrievalContract.finish
    conversation = retrieval.SelectedRetrievalContract.conversation
    authorize_query = retrieval.SelectedRetrievalContract.authorize_query
    query_facts = retrieval.SelectedRetrievalContract.query_facts
    revoke = retrieval.SelectedRetrievalContract.revoke
    mutate = sources.SelectedSourcesContract.mutate

    def prepare_pages(self):
        self.prepare()
        self.target_conversation = self.conversation()
        self.targets = tuple(
            self.message(self.target_conversation, text=f"Synthetic private neighbor {index}")[0]
            for index in range(3)
        )
        self.maintenance_authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        result = service.reconcile()
        self.assertEqual((result.created, result.unavailable), (1, 0), result)
        self.finish(service, self.maintenance_authorization)
        self.bind_client()
        self.authorize_query()

    def bind_client(self):
        federation = retrieval.AppRelevanceFederationEndpoint(
            query_service=self.composition.query_service,
            authorization_ceremony=self.composition.authorization_ceremony,
            maintenance_runtime=self.composition.maintenance_runtime,
            maintenance_authorization_ceremony=self.composition.maintenance_authorization_ceremony,
        )
        self.endpoint = AppRelevanceMessageNeighborhoodEndpoint(
            app_home=self.home, query_service=self.composition.query_service
        )
        services = replace(
            _route_app(federation).state.services,
            spatial_semantic_neighborhood_endpoint=self.endpoint,
        )
        self.client = self.enterContext(TestClient(create_asgi_app(services=services)))

    def page(self, cursor=None, *, page_size=1):
        return self.client.post(
            API,
            headers=AUTHORIZATION,
            json={
                "focus_session_id": self.focus,
                **({"page_size": page_size} if cursor is None else {"cursor": cursor}),
            },
        )

    def test_warm_page_coordinates_join_source_promotion_and_plan(self):
        self.prepare_pages()
        self.assertEqual(self.page().status_code, 200)
        with patch.object(
            type(self.storage), "phase_session", wraps=self.storage.phase_session
        ) as phases:
            focus, provider, revision, watermark, presentation = self.endpoint._coordinates(
                self.focus, None
            )
        self.assertEqual(phases.call_count, 1)
        self.assertEqual(focus.focus_session_id, self.focus)
        self.assertTrue(provider.provider_id and presentation and watermark)
        self.assertGreater(revision, 0)

    def test_warm_query_preparation_joins_focus_source_and_projection(self):
        self.prepare_pages()
        self.assertEqual(self.page().status_code, 200)
        service = self.composition.query_service
        with patch.object(
            type(self.storage), "phase_session", wraps=self.storage.phase_session
        ) as phases:
            focus, routes, projections = service._read_query_preparation(
                focus_session_id=self.focus,
                focus_turn_id=None,
                source_plugin_ids=(MESSAGE_SOURCE_PLUGIN_ID,),
            )
        self.assertEqual(phases.call_count, 1)
        self.assertEqual(focus.focus_session_id, self.focus)
        self.assertEqual(
            tuple(route.source.source_plugin_id for route in routes), (MESSAGE_SOURCE_PLUGIN_ID,)
        )
        self.assertEqual(tuple(projections), (MESSAGE_SOURCE_PLUGIN_ID,))
        self.assertIsNotNone(projections[MESSAGE_SOURCE_PLUGIN_ID].local_execution_binding)

    def test_actual_http_pages_preserve_scores_without_query_or_embedding_replay(self):
        self.prepare_pages()
        owner = self.composition.query_service
        check = owner._response_is_current
        accepted = []

        def capture_response(*args, **values):
            accepted.extend(values["response"].payload["claims"])
            return check(*args, **values)

        with patch.object(owner, "_response_is_current", capture_response):
            response = self.page()
        pages = []
        for _ in range(3):
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            page = response.json()
            pages.append(page)
            self.assertEqual(page["state"], "ready")
            self.assertEqual(len(page["edges"]), 1)
            edge = page["edges"][0]
            original = next(
                claim
                for claim in accepted
                if claim["target"]["brane_id"] == edge["target_brane_id"]
            )
            self.assertEqual(edge["rank"], original["rank"])
            for key, value in original["score"].items():
                self.assertEqual(edge["score_details"][key], value)
            self.assertEqual(edge["score_details"]["metric"], "cosine_similarity")
            self.assertEqual(edge["score"], float(edge["score_details"]["value"]))
            self.assertGreaterEqual(edge["score"], -1.0)
            self.assertLessEqual(edge["score"], 1.0)
            self.assertEqual(len(self.query_facts()), 4)
            if page["next_cursor"] is None:
                break
            response = self.page(page["next_cursor"])
        self.assertEqual(len(pages), 3)
        self.assertIsNone(pages[-1]["next_cursor"])
        self.assertEqual({page["edges"][0]["target_brane_id"] for page in pages}, set(self.targets))
        self.assertEqual([page["edges"][0]["rank"] for page in pages], [1, 2, 3])
        self.assertEqual(len({page["conversation_watermark"] for page in pages}), 1)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_page_reuses_bounded_content_reads_with_identical_scalar_results(self):
        self.prepare_pages()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            store_type = type(session.structured_content)
        original, calls = store_type.read_set, []

        def batch(store, requests, *, max_bytes):
            values = original(store, requests, max_bytes=max_bytes)
            if values is not None:
                calls.append((len(requests), max_bytes))
            return values

        with patch.object(store_type, "read_set", batch):
            response = self.page(page_size=24)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn((4, 65_536), calls)
        with patch.object(store_type, "read_batch", None):
            scalar = self.page(page_size=24)
        self.assertEqual(scalar.status_code, 200, scalar.text)
        for key in ("nodes", "edges", "state", "candidate_snapshot_truncated"):
            self.assertEqual(response.json()[key], scalar.json()[key])

    def test_page_reuses_exact_pure_ranking_but_rechecks_current_permissions(self):
        self.prepare_pages()
        resolver = self.composition.query_service._resolve_host_local_execution_binding.__self__
        invoke, calls = resolver._invoke_planner, []

        def observe(facet, request):
            calls.append(request)
            return invoke(facet, request)

        with patch.object(resolver, "_invoke_planner", observe):
            first = self.page()
            self.assertEqual(first.status_code, 200, first.text)
            ranked = [request for request in calls if request.phase.value == "revalidate_ranking"]
            self.assertEqual(len(ranked), 1)
            calls.clear()
            second = self.page(first.json()["next_cursor"])
            self.assertEqual(second.status_code, 200, second.text)
            self.assertEqual(calls, [])
            self.revoke(self.maintenance_authorization)
            denied = self.page()
        self.assertEqual(denied.status_code, 503, denied.text)
        self.assertNotIn("nodes", denied.json())
        self.assertEqual(len(self.query_facts()), 4)

    def test_page_authorizes_all_content_selectors_before_batch_read(self):
        self.prepare_pages()
        read = self.endpoint._message_facts

        def missing_ownership(source, *args):
            # The provider reads its own focus before the endpoint selects page bodies.
            self.enterContext(no_content_reads(type(source.session.structured_content)))
            return replace(read(source, *args), conversations=())

        with patch.object(self.endpoint, "_message_facts", side_effect=missing_ownership) as facts:
            response = self.page(page_size=24)
        facts.assert_called_once()
        self.assertEqual(response.status_code, 409, response.text)
        self.assertNotIn("nodes", response.json())

    def cursor(self):
        response = self.page()
        self.assertEqual(response.status_code, 200, response.text)
        cursor = response.json()["next_cursor"]
        self.assertIsNotNone(cursor)
        return cursor

    def assert_withheld(self, cursor, status):
        before = self.query_facts()
        response = self.page(cursor)
        self.assertEqual(response.status_code, status, response.text)
        self.assertNotIn("nodes", response.json())
        self.assertNotIn("edges", response.json())
        self.assertNotIn("synthetic-sensitive-driver-detail", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        for target in self.targets:
            self.assertNotIn(target, response.text)
        self.assertEqual(self.query_facts(), before)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_query_grant_revocation_closes_continuation(self):
        self.prepare_pages()
        cursor = self.cursor()
        grant = self.composition.query_service.inspect_source(MESSAGE_SOURCE_PLUGIN_ID).active_grant
        with self.storage.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
                actor_id="synthetic.operator",
            )
        self.assert_withheld(cursor, 403)

    def test_coordinate_cleanup_failure_withholds_cached_page(self):
        self.prepare_pages()
        cursor = self.cursor()
        read = self.endpoint._storage.read

        @contextmanager
        def unsettled():
            with read() as storage:
                yield storage
            raise CoreStorageUnavailable("synthetic coordinate cleanup failure")

        with patch.object(self.endpoint._storage, "read", unsettled):
            self.assert_withheld(cursor, 503)

    def test_maintenance_grant_revocation_closes_continuation(self):
        self.prepare_pages()
        cursor = self.cursor()
        self.revoke(self.maintenance_authorization)
        self.assert_withheld(cursor, 503)

    def test_committed_source_growth_invalidates_retained_page(self):
        self.prepare_pages()
        cursor = self.cursor()
        self.message(self.target_conversation, text="Synthetic later source commit")
        # Current index readiness closes before cursor comparison after growth.
        self.assert_withheld(cursor, 503)

    def test_archived_focus_closes_continuation(self):
        self.prepare_pages()
        cursor = self.cursor()
        self.mutate(self.focus, "archive")
        self.assert_withheld(cursor, 409)

    def test_revocation_after_materialization_withholds_page(self):
        from branespace.app.server.features.spatial_semantic_neighborhoods import relevance

        self.prepare_pages()
        cursor = self.cursor()
        decode = relevance.message_content_payload_from_bytes
        coordinates = self.endpoint._coordinates
        materialized = []
        interventions = []

        def observe_content(raw):
            value = decode(raw)
            materialized.append(True)
            return value

        def revoke_before_release(*args, **values):
            # The endpoint closes both its materialization snapshot and its
            # physical read lease before checking coordinates for disclosure.
            # A snapshot exit alone still holds the enclosing read lease.
            if materialized and not interventions:
                self.revoke(self.maintenance_authorization)
                interventions.append(True)
            return coordinates(*args, **values)

        with (
            patch.object(relevance, "message_content_payload_from_bytes", observe_content),
            patch.object(self.endpoint, "_coordinates", revoke_before_release),
        ):
            self.assert_withheld(cursor, 503)
        self.assertTrue(materialized)
        self.assertEqual(interventions, [True])
        grant = self.maintenance_authorization.maintenance_authority_scope.grant
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record, revision = session.scoped_permissions.get_current_with_event_revision(
                **asdict(grant)
            )
        self.assertEqual(str(record.status), "revoked")
        self.assertGreater(revision, 0)

    def test_retained_storage_history_and_home_cannot_be_replaced(self):
        self.prepare_pages()
        cursor = self.cursor()
        with self.assertRaises(CoreStorageUnavailable):
            AppRelevanceMessageNeighborhoodEndpoint(
                app_home=self.home / "other", query_service=self.composition.query_service
            )
        selected = self.composition.query_service._projection_storage
        history_id = str(uuid4())
        foreign = replace(
            selected.history,
            history_id=history_id,
            identity=replace(selected.history.identity, history_id=history_id),
        )
        with patch.object(selected, "_history", foreign):
            self.assert_withheld(cursor, 409)

    def test_cursor_is_bound_to_http_caller_and_process_owner(self):
        self.prepare_pages()
        cursor = self.cursor()
        verifier = self.client.app.state.services.local_http_command_authority_verifier
        with patch.object(
            verifier,
            "verify",
            return_value=LocalHttpCommandAuthorityDecision(
                allowed=True,
                reason="allowed",
                authority_scope="local-node:different",
            ),
        ):
            self.assert_withheld(cursor, 422)
        self.bind_client()
        self.assert_withheld(cursor, 422)

    def test_target_event_read_failure_withholds_content_and_driver_details(self):
        self.prepare_pages()
        cursor = self.cursor()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            sequences = {
                session.relevance_messages.get(item).source_event_sequence for item in self.targets
            }
            event_store_type = type(session.events)
        read = event_store_type.get_event_at_sequence
        failures = []

        def fail_target_read(store, sequence):
            if sequence in sequences:
                failures.append(sequence)
                raise EventReadError("synthetic-sensitive-driver-detail")
            return read(store, sequence)

        with patch.object(event_store_type, "get_event_at_sequence", fail_target_read):
            self.assert_withheld(cursor, 503)
        self.assertTrue(failures)


class SQLiteSelectedMessagePagesTests(SelectedMessagePagesContract, unittest.TestCase):
    setUp = retrieval.SQLiteSelectedRetrievalTests.setUp


class PostgreSQLSelectedMessagePagesTests(SelectedMessagePagesContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleSelectedMessagePagesTests(SelectedMessagePagesContract, unittest.TestCase):
    setUp = retrieval.OracleSelectedRetrievalTests.setUp
