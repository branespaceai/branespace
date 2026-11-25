"""Frozen projection state through real query preparation and both HTTP adapters.

Only activated-route discovery and permission facts are supplied by fixtures.
The focus reader, coordinator, projection store, preparation, presentation
coordinate, and HTTP adapters remain production implementations.
"""

from __future__ import annotations

import unittest
from contextlib import closing
from dataclasses import replace
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.server.features.relevance_federation import AppRelevanceFederationEndpoint
from branespace.app.server.features.spatial_semantic_neighborhoods.relevance import (
    AppRelevanceMessageNeighborhoodEndpoint,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.maintenance.runtime import (
    RelevanceHostProjectionMaintenanceRuntime,
)
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionMaintenanceService,
)
from branespace.app.services.relevance.maintenance.worker import (
    RelevanceHostProjectionMaintenanceWorker,
)
from branespace.app.services.relevance.query.coordinator import (
    RelevanceCoordinationLaneState,
    RelevanceCoordinationResult,
)
from branespace.app.services.relevance.query.federation import (
    RelevanceFederationDiscoveryFailure,
    include_relevance_discovery_failures,
)
from branespace.app.services.relevance.query.local_execution import (
    RelevanceHostLocalExecutionUnavailable,
)
from branespace.app.services.relevance.query.preparation import (
    ProductionRelevanceQueryService,
    RelevanceIndexingPending,
)
from branespace.app.services.relevance.runtime.context import RelevanceQueryLocalExecutionBinding
from branespace.app.services.relevance.sources.catalog import _DiscoveredRoute, _ScopeFacts
from branespace.app.services.relevance.sources.coordinates import (
    RELEVANCE_HOST_LOCAL_SOURCE_COORDINATE_SCHEMA_ID,
    RelevanceHostLocalSourceCoordinate,
)
from branespace.app.services.relevance.sources.routes import resolve_relevance_route
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.relevance.queries.store import (
    RelevanceQueryOperationConflict,
    SQLiteRelevanceQueryOperationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionGeneration,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.relevance.query_operations import RelevanceQueryOperationKind
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.relevance.context import test_message_workflow as message_fixture
from tests.integration.relevance.federation.test_http import _route_app
from tests.integration.relevance.maintenance._fixtures import NOW, digest, metadata
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.app.server.test_relevance_federation_composition import _accepted_result
from tests.unit.app.services.relevance._route_fixtures import (
    authority_declaration,
    mounted_runtime,
    runtime_support,
    selected,
    selection,
    source,
)
from tests.unit.app.services.relevance.test_host_projection_planner_protocol import (
    _target,
    _vector_space,
)

FEDERATION_PATH = "/api/v1/relevance-federations/query"
SPATIAL_PATH = "/api/v1/spatial-semantic-neighborhoods/paged-query"
ATTENTION_DETAIL = (
    "Related-item indexing needs attention. A previous indexing request has an unconfirmed outcome."
)
ATTENTION_REASON = "relevance.indexing_needs_attention"


class IndexingAttentionHttpTests(unittest.TestCase):
    # Reuse only the disposable database/message fixture, not its test methods.
    setUpClass = classmethod(message_fixture.MessageRelevanceWorkflowTests.setUpClass.__func__)
    tearDownClass = classmethod(
        message_fixture.MessageRelevanceWorkflowTests.tearDownClass.__func__
    )
    event = message_fixture.MessageRelevanceWorkflowTests.event
    message = message_fixture.MessageRelevanceWorkflowTests.message

    def setUp(self):
        message_fixture.MessageRelevanceWorkflowTests.setUp(self)
        self.message(self.focus, "A focused test message")
        authority = authority_declaration()
        self.source = replace(
            source(authority=authority), source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID
        )
        self.provider_call = Mock(side_effect=AssertionError("provider must not run"))
        self.binding_resolver = Mock(side_effect=AssertionError("binding must not open"))

        def provider_handler(request, context):
            return self.provider_call(request, context)

        self.vector_space = _vector_space(_target(), dimensions=1536)
        provider = sqlite_storage_provider(self.home)
        with provider.session(readonly=True) as session, session.read_snapshot():
            provider = sqlite_storage_provider(self.home, expected_history=session.admitted_history)
        mounted = mounted_runtime(
            app_home=self.home,
            storage_provider=provider,
            handler=provider_handler,
            supports=(
                runtime_support(
                    authority_kind="core_local",
                    route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                    query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                ),
            ),
        )
        self.resolution = resolve_relevance_route(
            source=self.source,
            selected_authority=selected(authority, "local", None),
            mounted_runtime=mounted,
            provider_selection=selection(
                query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                data_egress_class="local_process",
            ),
        )
        self.sealed = self.resolution.sealed_route
        assert self.sealed is not None
        facets = RelevanceHostProjectionFacetSet.from_declarations(
            source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
            declarations=tuple(
                RelevanceHostProjectionFacetDeclaration(
                    facet.facet_id,
                    semantic_facet_declaration_digest(MESSAGE_SOURCE_PLUGIN_ID, facet),
                )
                for facet in self.source.semantic_facets
            ),
        )
        self.coordinate = RelevanceHostLocalSourceCoordinate(
            schema_id=RELEVANCE_HOST_LOCAL_SOURCE_COORDINATE_SCHEMA_ID,
            schema_version=1,
            source_authority_id=MESSAGE_SOURCE_AUTHORITY_ID,
            source_corpus_id=MESSAGE_SOURCE_CORPUS_ID,
            privacy_scope_digest=digest("3"),
            tenant_scope_digest=digest("4"),
            corpus_revision=1,
            maintenance_authority_scope_digest=digest("5"),
            authority_binding_digest=digest("6"),
            facet_set=facets,
        )
        self.discovered = _DiscoveredRoute(
            source=self.source,
            resolution=self.resolution,
            scope_facts=_ScopeFacts(
                source=self.coordinate.scope_facts,
                corpus_id=MESSAGE_SOURCE_CORPUS_ID,
                host_source_coordinate=self.coordinate,
            ),
            authority_scope=SimpleNamespace(digest=digest("7")),
            active_grant=object(),
        )
        self.service = ProductionRelevanceQueryService(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=mounted,
            resolve_host_local_execution_binding=self.binding_resolver,
        )
        for discover in ("_discover_routes", "_discover_routes_in_snapshot"):
            self.enterContext(patch.object(
                self.service, discover, side_effect=lambda **_: (self.discovered,)
            ))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLiteRelevanceHostProjectionCoordinationStore(
            self.connection,
            transactions=self.transactions,
        )
        self.runtime = SQLiteRuntimeStore(self.connection)
        services = _route_app(
            AppRelevanceFederationEndpoint(query_service=self.service)
        ).state.services
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    services,
                    spatial_semantic_neighborhood_endpoint=AppRelevanceMessageNeighborhoodEndpoint(
                        app_home=self.home,
                        query_service=self.service,
                    ),
                )
            )
        )

    def _metadata(self, generation):
        template = metadata(generation)
        ranking = replace(template.ranking_descriptor, vector_space_digest=self.vector_space.digest)
        route = self.coordinate.maintenance_route_digest(self.sealed)
        target = RelevanceHostProjectionGeneration(
            generation=generation,
            maintenance_route_digest=route,
            projection_space_digest=ranking.projection_space_digest,
            base_generation_digest=None,
        )
        provider = self.sealed.provider
        return RelevanceHostProjectionJobMetadata.from_parts(
            operation_route_digest=self.sealed.operation_route_digest,
            source_authority_id=self.coordinate.source_authority_id,
            source_corpus_id=self.coordinate.source_corpus_id,
            privacy_scope_digest=self.coordinate.privacy_scope_digest,
            tenant_scope_digest=self.coordinate.tenant_scope_digest,
            source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
            facet_set=self.coordinate.facet_set,
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            provider_runtime_artifact_digest=provider.provider_runtime_artifact_digest,
            embedding_target_digest=digest("e"),
            embedding_binding_digest=digest("f"),
            target_generation=target,
            base_generation=None,
            ranking_descriptor=ranking,
            maintenance_authority_scope_digest=self.coordinate.maintenance_authority_scope_digest,
        )

    def _create(self, generation=1):
        job_metadata = self._metadata(generation)
        with self.transactions.transaction() as scope:
            job = self.runtime.create_job(
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                payload=job_metadata.payload,
            )
            return self.store.create(
                scope=scope,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id,
                    metadata=job_metadata,
                ),
                target_corpus_revision=1,
                now=NOW,
            )

    def _acquire(self, record, *, store=None):
        return (self.store if store is None else store).acquire(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_lifecycle_state=RelevanceHostProjectionLifecycleState.ACTIVE,
            expected_acquisition_generation=0,
            now=NOW,
        )

    def _open(self, record, kind=RelevanceHostProjectionOperationKind.APPLY, *, store=None):
        return (self.store if store is None else store).begin_operation(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=record.acquisition_generation,
            expected_checkpoint_revision=record.checkpoint.revision,
            expected_target_revision=record.checkpoint.target_revision,
            operation_id=message_fixture.identity(),
            operation_kind=kind,
            from_revision=1,
            through_revision=1,
            batch_digest=digest("8")
            if kind is RelevanceHostProjectionOperationKind.APPLY
            else None,
            now=NOW,
        )

    def _freeze(self, generation=1):
        opened = self._open(self._acquire(self._create(generation)))
        return self.store.freeze_after_unknown_provider_effect(
            job_id=opened.job_id,
            authorization_digest=opened.authorization_digest,
            expected_lifecycle_state=opened.lifecycle_state,
            expected_acquisition_generation=opened.acquisition_generation,
            expected_checkpoint_revision=opened.checkpoint.revision,
            expected_target_revision=opened.checkpoint.target_revision,
            expected_inflight_operation=opened.inflight_operation,
            terminal_provider_outcome_digest=digest("9"),
            now=NOW,
        )

    def _promote(self, record=None, *, store=None):
        store = self.store if store is None else store
        record = self._acquire(self._create() if record is None else record, store=store)
        for kind in (
            RelevanceHostProjectionOperationKind.APPLY,
            RelevanceHostProjectionOperationKind.FINALIZE,
        ):
            opened = self._open(record, kind, store=store)
            operation = opened.inflight_operation
            record = store.advance_checkpoint(
                job_id=opened.job_id,
                authorization_digest=opened.authorization_digest,
                expected_acquisition_generation=opened.acquisition_generation,
                expected_checkpoint_revision=opened.checkpoint.revision,
                expected_target_revision=opened.checkpoint.target_revision,
                operation_id=operation.operation_id,
                operation_kind=kind,
                batch_digest=operation.batch_digest,
                indexed_through_revision=1,
                coverage=RelevanceHostProjectionCoverageState.COMPLETE,
                ranking_descriptor=opened.ranking_descriptor,
                provider_receipt_digest=digest("a"),
                now=NOW,
            )
        for method in (store.reserve_promotion, store.promote):
            record = method(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_acquisition_generation=record.acquisition_generation,
                expected_checkpoint_revision=record.checkpoint.revision,
                expected_target_revision=record.checkpoint.target_revision,
                now=NOW,
            )
        return record

    def _post(self, path):
        return self.client.post(
            path,
            headers={"Authorization": "Bearer relevance-test"},
            json={
                "focus_session_id": self.focus,
                "max_results" if path == FEDERATION_PATH else "page_size": 4,
            },
        )

    def _assert_read_only_responses(self, expected):
        before = tuple(self.connection.iterdump())
        with (
            patch.object(self.service, "_create_operation") as create,
            patch.object(self.service, "_query_invocation_lane") as invoke,
        ):
            for path, status in expected:
                with self.subTest(path=path):
                    response = self._post(path)
                    self.assertEqual(response.status_code, status, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    if status == 423:
                        self.assertEqual(response.json()["detail"], ATTENTION_DETAIL)
                    if status == 425:
                        self.assertEqual(response.headers["retry-after"], "2")
                        if path == FEDERATION_PATH:
                            self.assertEqual(
                                response.json(), {"detail": "relevance.indexing_pending"}
                            )
                    if status == 200:
                        self._assert_index_unavailable(response)
            create.assert_not_called()
            invoke.assert_not_called()
        self.binding_resolver.assert_not_called()
        self.provider_call.assert_not_called()
        self.assertEqual(tuple(self.connection.iterdump()), before)

    def _assert_index_unavailable(self, response):
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"], "unavailable")
        self.assertEqual(response.json()["results"], [])
        self.assertEqual(
            response.json()["routes"]["failed"][0]["failure_code"],
            "relevance.ranking_unavailable",
        )

    def test_frozen_source_reports_attention_through_both_real_pipelines_without_effects(self):
        frozen = self._freeze()
        self._assert_read_only_responses(((FEDERATION_PATH, 423), (SPATIAL_PATH, 423)))
        self.assertEqual(self.store.get(frozen.job_id), frozen)

    def test_source_quarantine_survives_route_drift(self):
        self._freeze()
        drifted = replace(self.coordinate, privacy_scope_digest=digest("b"))
        self.discovered = replace(
            self.discovered,
            scope_facts=_ScopeFacts(
                source=drifted.scope_facts,
                corpus_id=MESSAGE_SOURCE_CORPUS_ID,
                host_source_coordinate=drifted,
            ),
        )
        self._assert_read_only_responses(((FEDERATION_PATH, 423), (SPATIAL_PATH, 423)))

    def test_frozen_state_is_confined_to_exact_authority_corpus_and_source(self):
        self._freeze()
        original = self.discovered
        for coordinate in (
            replace(self.coordinate, source_authority_id="example.other/local"),
            replace(self.coordinate, source_corpus_id="example.other.corpus"),
        ):
            with self.subTest(coordinate=coordinate.stable_identity_digest):
                self.discovered = replace(
                    original,
                    scope_facts=_ScopeFacts(
                        source=coordinate.scope_facts,
                        corpus_id=coordinate.source_corpus_id,
                        host_source_coordinate=coordinate,
                    ),
                )
                self._assert_read_only_responses(((FEDERATION_PATH, 200), (SPATIAL_PATH, 503)))
        other_source = replace(self.source, source_plugin_id="example.other")
        other_resolution = resolve_relevance_route(
            source=other_source,
            selected_authority=selected(other_source.authority, "local", None),
            mounted_runtime=self.service._mounted_runtime,
            provider_selection=selection(
                query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                data_egress_class="local_process",
            ),
        )
        self.discovered = replace(original, source=other_source, resolution=other_resolution)
        self._assert_read_only_responses(((FEDERATION_PATH, 503),))

    def test_frozen_successor_prevents_release_of_an_older_ready_index(self):
        promoted = self._promote()
        self._freeze(generation=2)
        self._assert_read_only_responses(((FEDERATION_PATH, 423), (SPATIAL_PATH, 423)))
        self.assertEqual(self.store.get(promoted.job_id), promoted)

    def test_active_build_remains_pending_and_missing_index_remains_unavailable(self):
        self._assert_read_only_responses(((FEDERATION_PATH, 200), (SPATIAL_PATH, 503)))
        self._create()
        self._assert_read_only_responses(((FEDERATION_PATH, 425), (SPATIAL_PATH, 425)))

    def test_promotion_between_readiness_reads_does_not_invent_a_missing_index(self):
        building = self._create()
        original = SQLiteRelevanceHostProjectionCoordinationStore.get_promoted_for_route
        promotions = []
        approaching_write = Event()
        finished = Event()

        def promote():
            try:
                with closing(connect_existing_database(database_path(self.home))) as connection:
                    store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
                    approaching_write.set()
                    promotions.append(self._promote(building, store=store))
            except BaseException as error:
                promotions.append(error)
            finally:
                finished.set()

        worker = Thread(target=promote, daemon=True)

        def promote_after_read(store, route):
            result = original(store, route)
            worker.start()
            self.assertTrue(approaching_write.wait(5))
            # The rollback journal blocks this writer until the reader releases
            # its snapshot. Without a snapshot, promotion commits here instead.
            finished.wait(1)
            return result

        # A second real SQLite connection promotes after the first read. The
        # readiness observation must still see its coherent earlier build,
        # rather than combining "not promoted yet" with "no longer building".
        try:
            with (
                patch.object(
                    SQLiteRelevanceHostProjectionCoordinationStore,
                    "get_promoted_for_route",
                    promote_after_read,
                ),
                self.assertRaises(RelevanceIndexingPending),
            ):
                self.service.presentation_coordinate(MESSAGE_SOURCE_PLUGIN_ID)
        finally:
            if worker.ident is not None:
                worker.join(6)
        self.assertFalse(worker.is_alive())
        self.assertTrue(finished.is_set())
        self.assertEqual(promotions, [self.store.get(building.job_id)])
        self.assertEqual(
            self.store.get(building.job_id).lifecycle_state,
            RelevanceHostProjectionLifecycleState.PROMOTED,
        )
        self.binding_resolver.assert_not_called()
        self.provider_call.assert_not_called()

    def test_lag_without_a_build_does_not_invent_an_uncertain_effect(self):
        promoted = self._promote()
        self.message(self.other, "A later canonical message")
        coordinate = replace(self.coordinate, corpus_revision=2)
        self.discovered = replace(
            self.discovered,
            scope_facts=_ScopeFacts(
                source=coordinate.scope_facts,
                corpus_id=coordinate.source_corpus_id,
                host_source_coordinate=coordinate,
            ),
        )
        self._assert_read_only_responses(((FEDERATION_PATH, 200), (SPATIAL_PATH, 503)))
        self.assertEqual(self.store.get(promoted.job_id), promoted)

    def _prepare_incremental_wait(self):
        promoted = self._promote()
        self.message(self.other, "A later canonical message")
        coordinate = replace(self.coordinate, corpus_revision=2)
        self.discovered = replace(
            self.discovered,
            scope_facts=_ScopeFacts(
                source=coordinate.scope_facts,
                corpus_id=coordinate.source_corpus_id,
                host_source_coordinate=coordinate,
            ),
        )
        self.binding_resolver.side_effect = None
        binding = RelevanceQueryLocalExecutionBinding(
            vector_space=self.vector_space,
            open_projection_storage=Mock(side_effect=AssertionError("must not open")),
            embed_query=Mock(side_effect=AssertionError("must not embed")),
            revalidate_currentness=Mock(),
        )
        self.binding_resolver.return_value = binding
        preplan = Mock(side_effect=AssertionError("must not plan"))
        complete_plan = Mock(side_effect=AssertionError("must not plan"))
        owner = RelevanceHostProjectionMaintenanceService(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=self.service._mounted_runtime,
            resolve_embedding_preplan=preplan,
            complete_provider_plan=complete_plan,
        )
        # Only exact grant and mounted-facet facts are fixtures. The real owner
        # thread is held before its next poll, with no successor Job admitted.
        owner._active_authority_scopes = Mock(
            return_value=(
                SimpleNamespace(digest=self.coordinate.maintenance_authority_scope_digest),
            )
        )
        owner._require_authorization = Mock()
        owner._planner._worker_for_route = Mock(return_value=object())
        entered, release = Event(), Event()

        def reconcile():
            entered.set()
            release.wait(10)

        worker = RelevanceHostProjectionMaintenanceWorker(
            reconcile=reconcile,
            run_once=lambda: False,
            poll_interval_seconds=60,
        )
        runtime = RelevanceHostProjectionMaintenanceRuntime(service=owner, worker=worker)

        def cleanup():
            release.set()
            worker.stop()
            preplan.assert_not_called()
            complete_plan.assert_not_called()
            binding.open_projection_storage.assert_not_called()
            binding.embed_query.assert_not_called()
            self.provider_call.assert_not_called()

        self.addCleanup(cleanup)
        self.service._host_local_maintenance_pending = runtime.incremental_maintenance_pending
        return promoted, runtime, entered, release

    def _assert_incremental_read_only_responses(self, status, *, federation_status=None):
        before = tuple(self.connection.iterdump())
        with patch.object(self.service, "_create_operation") as create:
            for path in (FEDERATION_PATH, SPATIAL_PATH):
                response = self._post(path)
                expected = federation_status if path == FEDERATION_PATH else None
                self.assertEqual(
                    response.status_code, status if expected is None else expected, response.text
                )
                if expected == 200:
                    self._assert_index_unavailable(response)
                if status == 425:
                    self.assertEqual(response.headers["retry-after"], "2")
            create.assert_not_called()
        self.assertEqual(tuple(self.connection.iterdump()), before)

    def test_authorized_incremental_catchup_is_pending_before_worker_admission(self):
        promoted, runtime, entered, release = self._prepare_incremental_wait()
        # Constructing an owner does not prove it is actually scheduling work.
        self._assert_incremental_read_only_responses(503, federation_status=200)
        runtime.worker.start()
        self.assertTrue(entered.wait(2))
        self._assert_incremental_read_only_responses(425)
        self.assertEqual(self.store.get(promoted.job_id), promoted)
        release.set()
        runtime.worker.stop()
        self._assert_incremental_read_only_responses(503, federation_status=200)

    def test_incremental_wait_requires_current_target_grants_and_worker_facet(self):
        _, runtime, entered, _ = self._prepare_incremental_wait()
        runtime.worker.start()
        self.assertTrue(entered.wait(2))
        self._assert_incremental_read_only_responses(425)
        owner = runtime.service
        scopes = owner._active_authority_scopes.return_value
        owner._active_authority_scopes.return_value = ()
        self._assert_incremental_read_only_responses(503, federation_status=200)
        owner._active_authority_scopes.return_value = scopes
        owner._active_authority_scopes.side_effect = RelevanceHostProjectionMaintenanceUnavailable(
            "scope enumeration unavailable"
        )
        self._assert_incremental_read_only_responses(503, federation_status=200)
        owner._active_authority_scopes.side_effect = None
        owner._planner._worker_for_route.side_effect = (
            RelevanceHostProjectionMaintenanceUnavailable("runtime changed")
        )
        self._assert_incremental_read_only_responses(503, federation_status=200)
        owner._planner._worker_for_route.side_effect = None
        for reason in ("embedding target changed", "model permission revoked"):
            with self.subTest(reason=reason):
                self.binding_resolver.side_effect = RelevanceHostLocalExecutionUnavailable(reason)
                self._assert_incremental_read_only_responses(503)

    def test_incremental_wait_survives_admission_during_binding_validation(self):
        _, runtime, entered, _ = self._prepare_incremental_wait()
        runtime.worker.start()
        self.assertTrue(entered.wait(2))

        def admit(**_):
            self._admit_successor_from_request_thread()
            return self.binding_resolver.return_value

        self.binding_resolver.side_effect = admit
        with patch.object(self.service, "_create_operation") as create:
            response = self._post(FEDERATION_PATH)
            self.assertEqual(response.status_code, 425, response.text)
            create.assert_not_called()

    def test_incremental_wait_survives_promotion_during_binding_validation(self):
        _, runtime, entered, _ = self._prepare_incremental_wait()
        runtime.worker.start()
        self.assertTrue(entered.wait(2))

        def promote(**_):
            self._admit_successor_from_request_thread(promote=True)
            return self.binding_resolver.return_value

        self.binding_resolver.side_effect = promote
        with patch.object(self.service, "_create_operation") as create:
            response = self._post(FEDERATION_PATH)
            self.assertEqual(response.status_code, 425, response.text)
            create.assert_not_called()

    def test_incremental_wait_rejects_target_drift_during_binding_validation(self):
        _, runtime, entered, _ = self._prepare_incremental_wait()
        runtime.worker.start()
        self.assertTrue(entered.wait(2))
        changed = RelevanceHostProjectionJobMetadata.from_payload(
            {**self._metadata(2).payload, "embedding_target_digest": digest("c")}
        )
        admitted = []

        def admit(**_):
            admitted.append(self._admit_successor_from_request_thread(metadata=changed))
            return self.binding_resolver.return_value

        self.binding_resolver.side_effect = admit
        with patch.object(self.service, "_create_operation") as create:
            response = self._post(FEDERATION_PATH)
            self.assertEqual(len(admitted), 1)
            self._assert_index_unavailable(response)
            create.assert_not_called()

    def _admit_successor_from_request_thread(self, *, promote=False, metadata=None):
        # TestClient invokes the resolver in its HTTP thread; keep actual Job
        # admission on a connection owned by that thread, just as a worker does.
        with closing(connect_existing_database(database_path(self.home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteRelevanceHostProjectionCoordinationStore(
                connection, transactions=transactions
            )
            metadata = self._metadata(2) if metadata is None else metadata
            with transactions.transaction() as scope:
                job = SQLiteRuntimeStore(connection).create_job(
                    job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                    payload=metadata.payload,
                )
                successor = store.create(
                    scope=scope,
                    authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                        job_id=job.id, metadata=metadata
                    ),
                    target_corpus_revision=1,
                    now=NOW,
                )
            if promote:
                return self._promote(successor, store=store)
            return successor

    def test_incremental_wait_never_conceals_an_invalidated_successor(self):
        _, runtime, entered, _ = self._prepare_incremental_wait()
        runtime.worker.start()
        self.assertTrue(entered.wait(2))
        successor = self._create(generation=2)
        self.store.invalidate(
            job_id=successor.job_id,
            authorization_digest=successor.authorization_digest,
            expected_lifecycle_state=successor.lifecycle_state,
            expected_acquisition_generation=successor.acquisition_generation,
            expected_checkpoint_revision=successor.checkpoint.revision,
            expected_target_revision=successor.checkpoint.target_revision,
            now=NOW,
        )
        self._assert_incremental_read_only_responses(503, federation_status=200)

    def test_incremental_wait_never_conceals_an_unknown_successor(self):
        _, runtime, entered, _ = self._prepare_incremental_wait()
        runtime.worker.start()
        self.assertTrue(entered.wait(2))
        frozen = self._freeze(generation=2)
        self._assert_incremental_read_only_responses(423)
        self.assertEqual(self.store.get(frozen.job_id), frozen)
        self.binding_resolver.assert_not_called()

    def test_pending_federation_requires_every_lane_to_be_undispatched_and_deferrable(self):
        self._create()
        pending = self.service.query(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        lane = pending.lanes[0]
        accepted = _accepted_result()
        for reason, state, request, status in (
            ("relevance.query_busy", lane.state, None, 425),
            ("relevance.scoped_grant_unavailable", lane.state, None, 503),
            ("relevance.ranking_unavailable", lane.state, None, 200),
            (ATTENTION_REASON, lane.state, None, 423),
            (
                "relevance.indexing_pending",
                RelevanceCoordinationLaneState.INVOCATION_FAILED,
                accepted.lanes[0].request,
                503,
            ),
        ):
            with self.subTest(reason=reason, state=state):
                mixed = replace(
                    pending,
                    lanes=(
                        lane,
                        replace(
                            lane,
                            source_plugin_id="example.other",
                            reason_code=reason,
                            state=state,
                            request=request,
                        ),
                    ),
                )
                with patch.object(self.service, "query", return_value=mixed):
                    self.assertEqual(self._post(FEDERATION_PATH).status_code, status)

        # Accepted work is returned once as partial, never a whole-federation retry.
        mixed = RelevanceCoordinationResult(
            lanes=(*accepted.lanes, *pending.lanes),
            federation=include_relevance_discovery_failures(
                accepted.federation,
                (
                    RelevanceFederationDiscoveryFailure(
                        source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
                        failure_code="relevance.indexing_pending",
                    ),
                ),
            ),
        )
        with patch.object(self.service, "query", return_value=mixed):
            response = self._post(FEDERATION_PATH)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"], "partial")
        self.assertTrue(response.json()["results"])

    def test_promoted_index_still_resolves_with_exact_ready_coordinate(self):
        promoted = self._promote()
        open_database = Mock(side_effect=AssertionError("provider database must not open"))
        embed_query = Mock(side_effect=AssertionError("model must not run"))
        currentness = Mock()
        binding = RelevanceQueryLocalExecutionBinding(
            vector_space=self.vector_space,
            open_projection_storage=open_database,
            embed_query=embed_query,
            revalidate_currentness=currentness,
        )
        self.binding_resolver.side_effect = None
        self.binding_resolver.return_value = binding
        before = tuple(self.connection.iterdump())
        projection = self.service._resolve_host_local_projection(
            self.discovered, sealed_route=self.sealed
        )
        self.assertEqual(projection.promoted_record, promoted)
        self.assertIs(projection.local_execution_binding, binding)
        self.assertTrue(
            self.service.presentation_coordinate(MESSAGE_SOURCE_PLUGIN_ID).startswith("sha256:")
        )
        self.assertEqual(tuple(self.connection.iterdump()), before)
        self.provider_call.assert_not_called()
        open_database.assert_not_called()
        embed_query.assert_not_called()
        currentness.assert_called_once_with()

    def test_occupied_query_route_is_retryable_only_before_dispatch(self):
        self._promote()
        self.binding_resolver.side_effect = None
        self.binding_resolver.return_value = RelevanceQueryLocalExecutionBinding(
            vector_space=self.vector_space,
            open_projection_storage=Mock(side_effect=AssertionError("must not open")),
            embed_query=Mock(side_effect=AssertionError("must not embed")),
            revalidate_currentness=Mock(),
        )
        focus = self.service._read_completed_focus(focus_session_id=self.focus, focus_turn_id=None)
        active = self.service._create_operation(
            kind=RelevanceQueryOperationKind.QUERY,
            sealed_route=self.sealed,
            focus_digest=focus.focus_digest,
            focus_session_id=self.focus,
        )
        operations = SQLiteRelevanceQueryOperationStore(self.connection)
        for consumed in (False, True):
            if consumed:
                operations.bind_authority_scope(
                    operation_id=active.operation_id,
                    operation_nonce=active.operation_nonce,
                    authority_scope_digest=digest("7"),
                    now=NOW,
                )
                active = operations.consume_nonce(
                    operation_id=active.operation_id,
                    operation_nonce=active.operation_nonce,
                    operation_kind=RelevanceQueryOperationKind.QUERY,
                    authority_scope_digest=digest("7"),
                    now=NOW,
                )
            before = tuple(self.connection.iterdump())
            for path in (SPATIAL_PATH, FEDERATION_PATH):
                with self.subTest(path=path, consumed=consumed):
                    response = self._post(path)
                    self.assertEqual(response.status_code, 429, response.text)
                    self.assertEqual(response.json(), {"detail": "relevance.query_busy"})
                    self.assertEqual(response.headers["retry-after"], "2")
                    self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(tuple(self.connection.iterdump()), before)
            self.assertEqual(operations.get(active.operation_id), active)
        self.provider_call.assert_not_called()

        # A custody failure has no such admission proof and must not invite retry.
        with patch.object(
            self.service, "_create_operation", side_effect=RelevanceQueryOperationConflict
        ):
            for path in (SPATIAL_PATH, FEDERATION_PATH):
                self.assertEqual(self._post(path).status_code, 503)

        busy = self.service.query(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        accepted = _accepted_result()
        mixed = RelevanceCoordinationResult(
            lanes=(*accepted.lanes, *busy.lanes),
            federation=include_relevance_discovery_failures(
                accepted.federation,
                (
                    RelevanceFederationDiscoveryFailure(
                        source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
                        failure_code="relevance.query_busy",
                    ),
                ),
            ),
        )
        with patch.object(self.service, "query", return_value=mixed):
            response = self._post(FEDERATION_PATH)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"], "partial")
        self.assertTrue(response.json()["results"])

    def test_mixed_unavailable_lanes_keep_attention_without_losing_accepted_results(self):
        self._freeze()
        blocked = self.service.query(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        self.assertEqual(blocked.lanes[0].reason_code, ATTENTION_REASON)
        missing = _DiscoveredRoute(
            source=replace(self.source, source_plugin_id="example.unavailable"),
            failure_code="relevance.provider_unavailable",
        )
        with patch.object(
            self.service, "_discover_routes", return_value=(self.discovered, missing)
        ):
            self.assertEqual(self._post(FEDERATION_PATH).status_code, 423)
        accepted = _accepted_result()
        mixed = RelevanceCoordinationResult(
            lanes=(*accepted.lanes, *blocked.lanes),
            federation=include_relevance_discovery_failures(
                accepted.federation,
                (
                    RelevanceFederationDiscoveryFailure(
                        source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
                        failure_code=ATTENTION_REASON,
                    ),
                ),
            ),
        )
        # This final assertion covers HTTP aggregation only; the frozen lane
        # above was produced by actual preparation against the durable store.
        with patch.object(self.service, "query", return_value=mixed):
            response = self._post(FEDERATION_PATH)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"], "partial")
        self.assertTrue(response.json()["results"])
        self.assertEqual(response.json()["routes"]["failed"][0]["failure_code"], ATTENTION_REASON)
