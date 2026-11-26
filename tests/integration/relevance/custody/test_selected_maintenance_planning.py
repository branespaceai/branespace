"""Maintenance planning reads the selected published Core before provider planning."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.relevance_federation.composition import (
    AppRelevanceFederationEndpoint,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.relevance.maintenance.authorization_ceremony import (
    RelevanceMaintenanceAuthorizationCeremony,
)
from branespace.app.services.relevance.maintenance.contracts import (
    PreparedRelevanceHostProjection,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionRouteDrifted,
)
from branespace.app.services.relevance.maintenance.custody import RelevanceHostProjectionJobCustody
from branespace.app.services.relevance.maintenance.planning import RelevanceHostProjectionPlanner
from branespace.app.services.relevance.sources.compatibility import read_promoted_maintenance_scope
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState as Coverage,
)
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.context import test_source_release_compatibility as compatibility
from tests.integration.relevance.custody import test_selected_catalog as catalog
from tests.integration.relevance.custody.test_selected_projection_coordination import (
    SelectedProjectionContract,
)
from tests.integration.relevance.federation.test_http import (
    AUTHORIZATION,
    _route_app,
)
from tests.integration.relevance.federation.test_http import (
    MAINTENANCE_AUTHORIZATIONS_PATH as INSPECT,
)
from tests.integration.relevance.federation.test_http import (
    MAINTENANCE_GRANT_PATH as GRANT,
)
from tests.integration.relevance.federation.test_http import (
    MAINTENANCE_REVOKE_PATH as REVOKE,
)
from tests.integration.relevance.maintenance._fixtures import NOW, metadata
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class PreplanReached(Exception):
    """Stop at the pure provider-plan boundary; this fixture dispatches no work."""


class SelectedMaintenancePlanningContract:
    arrange = catalog.SelectedCatalogContract.arrange
    conversation = catalog.SelectedCatalogContract.conversation
    message = catalog.SelectedCatalogContract.message
    prepare_catalog = catalog.SelectedCatalogContract.prepare
    new_owner = catalog.SelectedCatalogContract.new_owner
    events = catalog.SelectedCatalogContract.events
    fresh_preplan = compatibility.SourceReleaseCompatibilityTests.fresh_preplan
    runtime_service = SelectedProjectionContract.runtime_service
    acquire = SelectedProjectionContract.acquire
    begin = SelectedProjectionContract.begin
    settle = SelectedProjectionContract.settle
    fences = SelectedProjectionContract.fences
    finalize = SelectedProjectionContract.finalize
    promote = SelectedProjectionContract.promote

    def prepare(self):
        self.prepare_catalog()
        self.preplans = []
        self.stop_before_preplan = True
        self.planner = self.new_planner()

    def new_planner(self):
        def preplan(**values):
            self.preplans.append(values)
            if self.stop_before_preplan:
                raise PreplanReached
            # The closed, typed embedding preplan is the fixture boundary.
            # Source/route selection and the consent scope are derived by Core.
            return self.fresh_preplan(values["sealed_route"])

        return RelevanceHostProjectionPlanner(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            resolve_embedding_preplan=preplan,
            complete_provider_plan=lambda **_: self.fail("inspection requested ranking or content"),
        )

    def test_selected_catalog_and_coordinate_reach_the_pure_preplan_without_core_fallback(self):
        self.prepare()
        before = self.events()
        sources, records = self.planner.source_catalogs()
        source = next(
            value for value in sources if value.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID
        )
        with self.assertRaises(PreplanReached):
            self.planner.prepare_authorization_route(
                source=source,
                records=records.get(MESSAGE_SOURCE_PLUGIN_ID, ()),
                generation=None,
            )
        self.assertEqual(len(self.preplans), 1)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            revision, _ = session.relevance_messages.current_revision()
        self.assertEqual(self.preplans[0]["source_coordinate"].corpus_revision, revision)
        self.assertEqual(self.preplans[0]["generation"], 1)
        self.assertIsNone(self.preplans[0]["reuse_record"])
        self.assertEqual(self.events(), before)

    def test_next_planning_read_observes_new_messages_and_disabled_source(self):
        self.prepare()
        sources, records = self.planner.source_catalogs()
        source = next(s for s in sources if s.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID)
        with self.assertRaises(PreplanReached):
            self.planner.prepare_authorization_route(source=source, records=(), generation=None)
        previous = self.preplans[-1]["source_coordinate"].corpus_revision
        self.message(self.focus, text="A later synthetic message")
        with self.assertRaises(PreplanReached):
            self.planner.prepare_authorization_route(
                source=source, records=records.get(MESSAGE_SOURCE_PLUGIN_ID, ()), generation=None
            )
        self.assertGreater(self.preplans[-1]["source_coordinate"].corpus_revision, previous)
        disable_plugin(**self.arguments)
        self.assertEqual(self.planner.source_catalogs(), ((), {}))

    def test_catalogs_share_activation_facts_and_match_independent_readers(self):
        from branespace.app.services.extensions.domain_records.catalog import (
            list_activated_domain_record_types,
        )
        from branespace.app.services.relevance.maintenance import planning
        from branespace.app.services.relevance.sources.catalog import (
            list_activated_relevance_sources,
        )

        self.prepare()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            arguments = dict(
                app_home=self.home, plugin_source_roots=(self.root,), storage_session=session
            )
            expected_sources = list_activated_relevance_sources(**arguments)
            expected_records = list_activated_domain_record_types(**arguments)
        with patch.object(
            planning,
            "configuration_facts_for_session",
            wraps=planning.configuration_facts_for_session,
        ) as read:
            sources, records = self.planner.source_catalogs()
        self.assertEqual(sources, expected_sources)
        self.assertEqual(
            tuple(item for group in records.values() for item in group), expected_records
        )
        self.assertLessEqual(
            read.call_count, 1, "The two catalogs must not reload activation facts."
        )
        disable_plugin(**self.arguments)
        self.assertEqual(self.planner.source_catalogs(), ((), {}))

    def test_record_preparation_closes_host_snapshot_before_provider_and_reads_fresh_next_time(
        self,
    ):
        self.prepare()
        record = SimpleNamespace(
            authorization=SimpleNamespace(target_generation=SimpleNamespace(generation=1))
        )
        read = self.planner._read_storage
        active = []

        @contextmanager
        def observed_read(**options):
            with read(**options) as storage:
                active.append(storage)
                try:
                    yield storage
                finally:
                    active.pop()

        def provider(**values):
            self.assertEqual(active, [], "Provider planning must not hold the host snapshot.")
            self.preplans.append(values)
            self.message(self.focus, text="Synthetic source change during provider planning")
            raise PreplanReached

        with (
            patch.object(self.planner, "_read_storage", observed_read),
            patch.object(self.planner, "_resolve_embedding_preplan", provider),
        ):
            for _ in range(2):
                with self.assertRaises(PreplanReached):
                    self.planner._prepare_record_authorization(
                        record, source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID
                    )
        self.assertGreater(
            self.preplans[1]["source_coordinate"].corpus_revision,
            self.preplans[0]["source_coordinate"].corpus_revision,
        )
        disable_plugin(**self.arguments)
        with self.assertRaises(RelevanceHostProjectionRouteDrifted):
            self.planner._prepare_record_authorization(
                record, source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID
            )
        self.assertEqual(len(self.preplans), 2)

    def test_admission_callback_source_change_is_rejected_before_provider_planning(self):
        self.prepare()
        sources, records = self.planner.source_catalogs()
        source = next(item for item in sources if item.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID)

        def change_source(route, coordinate):
            self.message(self.focus, text="Synthetic source change during route admission")

        with self.assertRaises(RelevanceHostProjectionRouteDrifted):
            self.planner.prepare_authorization_route(
                source=source,
                records=records.get(source.source_plugin_id, ()),
                generation=None,
                admit_route=change_source,
            )
        self.assertEqual(self.preplans, [])

    def test_history_mismatch_is_unavailable_before_provider_planning(self):
        self.prepare()
        history = self.planner._storage._history
        history_id = str(uuid4())
        self.planner._storage._history = replace(
            history,
            history_id=history_id,
            identity=replace(history.identity, history_id=history_id),
        )
        with (
            self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
        ):
            self.planner.source_catalogs()
        self.assertEqual(self.preplans, [])

    def prepare_authorization(self):
        self.prepare()
        self.stop_before_preplan = False
        self.ceremony = RelevanceMaintenanceAuthorizationCeremony(
            app_home=self.home, planner=self.planner
        )
        endpoint = AppRelevanceFederationEndpoint(
            query_service=None, maintenance_authorization_ceremony=self.ceremony
        )
        self.client = self.enterContext(TestClient(_route_app(endpoint)))
        response = self.client.get(INSPECT, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        route = response.json()["routes"][0]
        self.assertEqual(route["state"], "permission_needed", route)
        self.request_scope = dict(
            source_plugin_id=route["source_plugin_id"],
            authority_scope_digest=route["authority_scope_digest"],
        )

    def request(self, *, active, **overrides):
        return self.client.post(
            GRANT if active else REVOKE,
            headers=AUTHORIZATION,
            json={
                **self.request_scope,
                "authorize_exact_scope" if active else "revoke_exact_scope": True,
                **overrides,
            },
        )

    def count(self, event_type):
        return sum(kind == event_type for _, kind in self.events())

    def test_http_grant_reopen_revoke_and_repetition_use_selected_storage(self):
        self.prepare_authorization()
        for active, state in ((True, "authorized"), (False, "permission_needed")):
            first = self.request(active=active)
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json()["routes"][0]["state"], state)
            before = self.events()
            repeated = self.request(active=active)
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(self.events(), before)
            reopened = RelevanceMaintenanceAuthorizationCeremony(
                app_home=self.home, planner=self.new_planner()
            )
            self.assertEqual(reopened.inspect().routes[0].state.value, state)
        self.assertEqual(self.count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 1)
        self.assertEqual(self.count(SCOPED_PERMISSION_REVOKED_EVENT_TYPE), 1)

    def test_unconfirmed_unauthenticated_or_changed_scope_cannot_grant(self):
        self.prepare_authorization()
        before = self.events()
        self.assertEqual(
            self.client.post(
                GRANT, json={**self.request_scope, "authorize_exact_scope": True}
            ).status_code,
            401,
        )
        self.assertEqual(self.request(active=True, authorize_exact_scope=False).status_code, 422)
        self.assertEqual(
            self.request(active=True, authority_scope_digest="sha256:" + "f" * 64).status_code, 409
        )
        self.assertEqual(self.events(), before)

    def test_failure_after_grant_rolls_back_the_permission_and_its_event(self):
        self.prepare_authorization()
        before = self.events()
        grant = ScopedPermissionGrantService.grant_in_current_transaction

        def fail_after_grant(service, **values):
            grant(service, **values)
            raise ScopedPermissionValidationError("synthetic post-grant failure")

        with patch.object(
            ScopedPermissionGrantService, "grant_in_current_transaction", fail_after_grant
        ):
            response = self.request(active=True)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("synthetic", response.text)
        self.assertEqual(self.events(), before)
        inspection = self.client.get(INSPECT, headers=AUTHORIZATION)
        self.assertEqual(inspection.json()["routes"][0]["state"], "permission_needed")

    def test_foreign_permission_participant_cannot_create_authority(self):
        self.prepare_authorization()
        before = self.events()
        provider_session = type(self.storage).session
        with self.storage.session() as foreign:

            @contextmanager
            def mixed(provider, *, readonly=False):
                with provider_session(provider, readonly=readonly) as session:
                    if not readonly:
                        session.scoped_permissions = foreign.scoped_permissions
                    yield session

            with patch.object(type(self.storage), "session", mixed):
                response = self.request(active=True)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.events(), before)

    def test_concurrent_grants_keep_one_canonical_event(self):
        self.prepare_authorization()
        barrier = Barrier(2, timeout=5)
        mutate = self.ceremony._mutate

        def simultaneous(operation, **values):
            barrier.wait()
            return mutate(operation, **values)

        with patch.object(self.ceremony, "_mutate", simultaneous), ThreadPoolExecutor(2) as pool:
            responses = tuple(pool.map(lambda _: self.request(active=True), range(2)))
        self.assertEqual(
            [r.status_code for r in responses], [200, 200], [r.text for r in responses]
        )
        self.assertEqual(self.count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 1)

    def test_reuse_reads_selected_job_and_revoked_grant_as_evidence_without_authority(self):
        self.prepare_authorization()
        self.assertEqual(self.request(active=True).status_code, 200)
        sources, records = self.planner.source_catalogs()
        source = next(s for s in sources if s.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID)
        authorization = self.planner.prepare_authorization_route(
            source=source, records=records.get(source.source_plugin_id, ()), generation=None
        )
        scope = authorization.maintenance_authority_scope
        # Provider receipts/ranking are fixture data: this proves the historical
        # Core join, not provider execution or the validity of generated vectors.
        prepared = PreparedRelevanceHostProjection(
            source=source,
            activated_records=authorization.activated_records,
            selected_authority=authorization.selected_authority,
            sealed_route=authorization.sealed_route,
            source_coordinate=authorization.source_coordinate,
            maintenance_authority_scope=scope,
            embedding_preplan=authorization.embedding_preplan,
            provider_plan=SimpleNamespace(
                ranking_descriptor=replace(
                    metadata(1).ranking_descriptor,
                    vector_space_digest=scope.embedding_vector_space_digest,
                ),
                embedding_target_digest=scope.embedding_target_digest,
                embedding_binding_digest=scope.embedding_binding_digest,
            ),
            worker=None,
        )
        custody = RelevanceHostProjectionJobCustody(self.home, mounted_runtime=self.mounted)
        record = custody.create_job(route=prepared, promoted=None, now=NOW)
        with self.storage.session() as session:
            opened = self.begin(session, self.acquire(session, record))
            settled = self.settle(
                session,
                opened,
                indexed=record.checkpoint.target_corpus_revision,
                coverage=Coverage.COMPLETE,
            )
            promoted = self.promote(session, self.finalize(session, settled))
        self.assertEqual(self.request(active=False).status_code, 200)
        with self.planner._read_storage() as storage:
            self.assertEqual(
                read_promoted_maintenance_scope(
                    app_home=self.home, promoted_record=promoted, storage=storage
                ),
                scope,
            )
        next_plan = self.planner.prepare_authorization_route(
            source=source, records=(), generation=None
        )
        self.assertEqual(next_plan.generation, 2)
        self.assertEqual(self.preplans[-1]["reuse_record"], promoted)
        self.assertEqual(self.ceremony.inspect().routes[0].state.value, "permission_needed")


class SQLiteSelectedMaintenancePlanningTests(
    SelectedMaintenancePlanningContract, unittest.TestCase
):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()


class PostgreSQLSelectedMaintenancePlanningTests(
    SelectedMaintenancePlanningContract, PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)

    def test_history_enrollment_between_inspection_and_write_cannot_grant(self):
        self.prepare_authorization()
        mutate = self.ceremony._mutate

        def enroll_then_mutate(operation, *, failure):
            self.storage = self.provider(self.enroll())
            mutate(operation, failure=failure)

        with patch.object(self.ceremony, "_mutate", enroll_then_mutate):
            response = self.request(active=True)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 0)

    def test_lost_commit_acknowledgement_does_not_retry_the_grant(self):
        self.prepare_authorization()
        provider_session = type(self.storage).session
        commits = []

        @contextmanager
        def lose_ack(provider, *, readonly=False):
            with provider_session(provider, readonly=readonly) as session:
                if readonly:
                    yield session
                    return
                execute = session._connection.execute

                def commit_then_fail(statement, *args, **kwargs):
                    result = execute(statement, *args, **kwargs)
                    if statement == "COMMIT":
                        commits.append(True)
                        raise OSError("synthetic acknowledgement lost")
                    return result

                with patch.object(session._connection, "execute", commit_then_fail):
                    yield session

        with patch.object(type(self.storage), "session", lose_ack):
            response = self.request(active=True)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("synthetic", response.text)
        self.assertEqual(commits, [True])
        self.assertEqual(self.count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 1)
        self.assertEqual(self.request(active=True).status_code, 200)
        self.assertEqual(self.count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 1)
