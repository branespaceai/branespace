"""Operator admission over real durable jobs, grants and the normal maintenance loop."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.relevance_federation.composition import (
    AppRelevanceFederationEndpoint,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceEmbeddingPermission,
    RelevanceEmbeddingPermissionNeeded,
    RelevanceReindexConflict,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.federation.test_http import AUTHORIZATION, _route_app
from tests.integration.relevance.maintenance import test_authorization as authority_fixture
from tests.integration.relevance.maintenance._fixtures import metadata
from tests.integration.relevance.maintenance.test_service import _MaintenanceHarness
from tests.unit.relevance.test_host_projection_maintenance_authority import _scope

ROOT = "/api/v1/relevance-federations/indexes"


class ReindexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Migrate once; each scenario has independent disposable state.
        from branespace.data_layer.sqlite.database.manager import connect_database

        cls.temp = tempfile.TemporaryDirectory()
        cls.baseline_home = Path(cls.temp.name) / "baseline"
        initialize_selected_core(cls.baseline_home)
        cls.baseline = connect_database(database_path(cls.baseline_home))

    @classmethod
    def tearDownClass(cls):
        cls.baseline.close()
        cls.temp.cleanup()

    def setUp(self):
        from branespace.data_layer.sqlite.database.manager import connect_database

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name)
        database_path(self.home).parent.mkdir(parents=True)
        connection = connect_database(database_path(self.home))
        self.baseline.backup(connection)
        connection.close()
        self.scope = _scope()
        self.service = authority_fixture._AuthorizationOnlyService(self.home)
        self.source = SimpleNamespace(
            source_plugin_id=self.scope.source_plugin_id,
            relevance_routes=(SimpleNamespace(kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION),),
            semantic_facets=("fixture",),
        )
        self.current_revision = 1
        self.compatible_promoted_generation = None
        self.service._planner = SimpleNamespace(
            source_catalogs=lambda **_: ((self.source,), {}),
            source_is_fully_promoted=lambda **_: False,
            prepare_reconciliation_inputs=lambda **values: self.prepare(storage=values["storage"]),
            _authorization_from_inputs=lambda **values: values["inputs"],
            prepare_authorization_route=self.prepare,
            complete_authorization_route=lambda authorization, require_maintenance_authorization: (
                require_maintenance_authorization(self.scope),
                authorization,
            )[1],
        )
        self.runtime = SimpleNamespace(service=self.service, wake=MagicMock())
        self.client = TestClient(
            _route_app(
                AppRelevanceFederationEndpoint(query_service=None, maintenance_runtime=self.runtime)
            )
        )

    def grant(self):
        grant = self.scope.grant
        with self.service._storage.open() as storage:
            ScopedPermissionGrantService(
                grants=storage.grants,
                events=storage.source.events,
                transactions=storage.source.transactions,
            ).grant(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope=self.scope.payload,
                authority_scope_digest=self.scope.digest,
                actor_id="synthetic.operator",
            )

    def prepare(self, *, storage=None, **_):
        if storage is not None:
            previous = storage.projections.get_latest_for_source(
                source_plugin_id=self.source.source_plugin_id
            )
        else:
            with self.service._database_sessions.readonly() as connection:
                previous = SQLiteRelevanceHostProjectionCoordinationStore(
                    connection
                ).get_latest_for_source(source_plugin_id=self.source.source_plugin_id)
        generation = (
            1 if previous is None else previous.authorization.target_generation.generation + 1
        )
        meta = metadata(
            generation,
            source_plugin_id=self.scope.source_plugin_id,
            provider_id=self.scope.provider_id,
            provider_plugin_id=self.scope.provider_plugin_id,
            maintenance_authority_scope_digest=self.scope.digest,
        )
        p = meta.payload
        coordinate = SimpleNamespace(
            **{
                key: p[key]
                for key in (
                    "source_authority_id",
                    "source_corpus_id",
                    "privacy_scope_digest",
                    "tenant_scope_digest",
                )
            },
            facet_set=meta.facet_set,
            corpus_revision=self.current_revision,
            maintenance_authority_scope_digest=self.scope.digest,
            maintenance_route_digest=lambda _: p["maintenance_route_digest"],
        )
        plan = SimpleNamespace(
            ranking_descriptor=meta.ranking_descriptor,
            embedding_target_digest=self.scope.embedding_target_digest,
            embedding_binding_digest=self.scope.embedding_binding_digest,
            selected_embedding_target=SimpleNamespace(
                provider_id=self.scope.embedding_provider_id, model_id=self.scope.embedding_model_id
            ),
            document_embedding_child=SimpleNamespace(
                binding=SimpleNamespace(
                    data_egress_class="local_process",
                    vector_space_digest=meta.ranking_descriptor.vector_space_digest,
                )
            ),
            compatible_promoted_generation=self.compatible_promoted_generation,
        )
        return SimpleNamespace(
            source=self.source,
            source_coordinate=coordinate,
            generation=generation,
            maintenance_authority_scope=self.scope,
            embedding_preplan=plan,
            provider_plan=plan,
            sealed_route=SimpleNamespace(
                dataset=SimpleNamespace(source_plugin_id=self.source.source_plugin_id),
                operation_route_digest=p["operation_route_digest"],
                provider=SimpleNamespace(
                    provider_id=self.scope.provider_id,
                    provider_plugin_id=self.scope.provider_plugin_id,
                    provider_runtime_artifact_digest=p["provider_runtime_artifact_digest"],
                ),
            ),
        )

    def inspect(self):
        result = self.client.get(ROOT, headers=AUTHORIZATION)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        return result.json()["indexes"][0]

    def request(self, value):
        return dict(
            source_plugin_id=value["source_plugin_id"],
            confirmation_digest=value["confirmation_digest"],
            confirmed=True,
        )

    def test_http_requires_authority_current_consent_and_existing_grants(self):
        self.assertEqual(self.client.get(ROOT).status_code, 401)
        preview = self.inspect()
        self.assertEqual(preview["state"], "permission_needed")
        self.assertFalse(preview["can_reindex"])
        body = self.request(preview)
        self.assertEqual(
            self.client.post(ROOT + "/reindex", headers=AUTHORIZATION, json=body).status_code, 409
        )
        self.grant()
        for invalid in (
            {**body, "confirmed": False},
            {**body, "confirmed": 1},
            {**body, "provider_id": "override"},
        ):
            self.assertEqual(
                self.client.post(
                    ROOT + "/reindex", headers=AUTHORIZATION, json=invalid
                ).status_code,
                422,
            )
        self.assertIsNone(self.inspect()["job_id"])
        self.runtime.wake.assert_not_called()

    def test_rebuild_survives_refresh_and_lost_start_reply_without_repeating(self):
        self.grant()
        before = self.inspect()
        body = self.request(before)
        result = self.client.post(ROOT + "/reindex", headers=AUTHORIZATION, json=body)
        self.assertEqual(result.status_code, 200, result.text)
        first_job = result.json()["job_id"]
        self.assertEqual(result.json()["total_revisions"], 1)
        self.assertEqual(self.inspect()["job_id"], first_job)
        self.assertEqual(
            self.client.post(ROOT + "/reindex", headers=AUTHORIZATION, json=body).status_code, 409
        )
        # A fresh worker instance resumes only the saved job.
        worker = _MaintenanceHarness(home=self.home, current_revision=1)
        for _ in range(4):
            worker.run_once()
        self.assertEqual(self.inspect()["state"], "ready")
        self.assertEqual(self.inspect()["job_id"], first_job)
        self.assertEqual(
            self.client.post(ROOT + "/reindex", headers=AUTHORIZATION, json=body).status_code, 409
        )
        # A new explicit rebuild creates a separate generation without seeding vectors.
        second = self.client.post(
            ROOT + "/reindex", headers=AUTHORIZATION, json=self.request(self.inspect())
        )
        self.assertEqual(second.status_code, 200, second.text)
        with self.service._database_sessions.readonly() as connection:
            store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
            self.assertEqual(store.get(first_job).lifecycle_state.value, "promoted")
            next_job = store.get(second.json()["job_id"])
            self.assertIsNone(next_job.base_generation)
            self.assertEqual(next_job.authorization.target_generation.generation, 2)

    def test_changed_target_invalidates_review_without_starting_any_work(self):
        self.grant()
        body = self.request(self.inspect())
        self.scope = replace(self.scope, embedding_target_digest="sha256:" + "e" * 64)
        self.grant()
        with self.assertRaises(RelevanceReindexConflict):
            self.service.start_reindex(**body)
        self.assertIsNone(self.inspect()["job_id"])

    def test_compatible_upgrade_requires_current_permission_without_reindexing(self):
        promoted = self._promote()
        self._compatible_upgrade(promoted)
        current = self.inspect()
        self.assertEqual(current["state"], "permission_needed")
        self.assertFalse(current["needs_reindex"])
        self.assertFalse(current["can_reindex"])
        self.grant()
        current = self.inspect()
        self.assertEqual(current["state"], "ready")
        self.assertFalse(current["needs_reindex"])
        self.assertIsNone(current["total_revisions"])
        self.assertEqual(current["job_id"], promoted.job_id)
        self.assertEqual(self._record(promoted.job_id), promoted)

    def test_required_rebuild_can_be_reviewed_with_its_permission_and_started_once(self):
        promoted = self._promote()
        self.scope = replace(self.scope, embedding_target_digest="sha256:" + "e" * 64)
        before = self.inspect()
        self.assertEqual(before["state"], "permission_needed")
        self.assertTrue(before["needs_reindex"])
        self.assertIsNone(before["total_revisions"])
        self.assertFalse(before["can_reindex"])
        request = self.request(before)
        self.grant()
        after = self.inspect()
        self.assertEqual(after["confirmation_digest"], before["confirmation_digest"])
        self.assertEqual(after["total_revisions"], self.current_revision)
        self.assertIsNone(after["completed_revisions"])
        started = self.client.post(ROOT + "/reindex", headers=AUTHORIZATION, json=request)
        self.assertEqual(started.status_code, 200, started.text)
        self.assertNotEqual(started.json()["job_id"], promoted.job_id)
        self.assertEqual(
            self.client.post(ROOT + "/reindex", headers=AUTHORIZATION, json=request).status_code,
            409,
        )

    def test_compatible_upgrade_skips_unchanged_corpus_and_seeds_only_new_work(self):
        promoted = self._promote()
        self._compatible_upgrade(promoted)
        # Existing permission never authorizes the new runtime binding.
        self.assertEqual(self.service.reconcile().created, 0)
        self.grant()
        self.assertEqual(self.service.reconcile().created, 0)
        self.current_revision = 2
        result = self.service.reconcile()
        self.assertEqual((result.created, result.unavailable), (1, 0))
        with self.service._database_sessions.readonly() as connection:
            successor = SQLiteRelevanceHostProjectionCoordinationStore(
                connection
            ).get_latest_for_source(source_plugin_id=self.source.source_plugin_id)
        self.assertEqual(successor.base_generation, promoted.as_promoted_base_generation())
        self.assertEqual(successor.checkpoint.target_corpus_revision, 2)
        self.assertEqual(
            successor.authorization.payload["embedding_binding_digest"],
            self.scope.embedding_binding_digest,
        )
        self.assertEqual(
            successor.authorization.payload["maintenance_authority_scope_digest"], self.scope.digest
        )
        self.assertEqual(self._record(promoted.job_id), promoted)

    def test_compatibility_marker_cannot_admit_a_different_generation(self):
        promoted = self._promote()
        self._compatible_upgrade(promoted)
        self.compatible_promoted_generation = replace(
            self.compatible_promoted_generation, checkpoint_digest="sha256:" + "1" * 64
        )
        self.grant()
        self.assertTrue(self.inspect()["needs_reindex"])
        self.assertEqual(self.service.reconcile().created, 0)
        self.assertEqual(self._record(promoted.job_id), promoted)

    def test_compatible_index_with_revoked_embedding_grant_requests_permission_only(self):
        promoted = self._promote()
        self._compatible_upgrade(promoted)
        permission = RelevanceEmbeddingPermission(
            caller_plugin_id=self.scope.provider_plugin_id,
            binding_digest=self.scope.embedding_binding_digest,
            authority_scope=ModelEmbeddingAuthorityScope.from_parts(
                provider_id=self.scope.embedding_provider_id,
                provider_plugin_id=self.scope.embedding_provider_plugin_id,
                provider_class="local_runtime",
                model_id=self.scope.embedding_model_id,
                vector_space_digest=promoted.ranking_descriptor.vector_space_digest,
                data_egress_class="local_process",
                connection_type_id=None,
            ),
            compatible_promoted_generation=promoted.as_promoted_base_generation(),
        )
        self.service._planner.prepare_authorization_route = MagicMock(
            side_effect=RelevanceEmbeddingPermissionNeeded(permission)
        )
        current = self.inspect()
        self.assertEqual(current["state"], "permission_needed")
        self.assertFalse(current["needs_reindex"])
        self.assertFalse(current["can_reindex"])
        self.assertEqual(self._record(promoted.job_id), promoted)

    def _promote(self):
        self.grant()
        created = self.client.post(
            ROOT + "/reindex", headers=AUTHORIZATION, json=self.request(self.inspect())
        ).json()
        worker = _MaintenanceHarness(home=self.home, current_revision=1)
        for _ in range(4):
            worker.run_once()
        record = self._record(created["job_id"])
        self.assertEqual(record.lifecycle_state.value, "promoted")
        return record

    def _compatible_upgrade(self, promoted):
        self.compatible_promoted_generation = promoted.as_promoted_base_generation()
        self.scope = replace(
            self.scope,
            embedding_target_digest="sha256:" + "6" * 64,
            embedding_binding_digest="sha256:" + "1" * 64,
        )

    def _record(self, job_id):
        with self.service._database_sessions.readonly() as connection:
            return SQLiteRelevanceHostProjectionCoordinationStore(connection).get(job_id)

    def test_changed_target_waits_for_the_previous_job_to_settle(self):
        self.grant()
        first = self.client.post(
            ROOT + "/reindex", headers=AUTHORIZATION, json=self.request(self.inspect())
        ).json()
        self.scope = replace(self.scope, embedding_target_digest="sha256:" + "e" * 64)
        self.grant()
        current = self.inspect()
        self.assertEqual(current["job_id"], first["job_id"])
        self.assertEqual(current["state"], "settling")
        self.assertTrue(current["needs_reindex"])
        self.assertFalse(current["can_reindex"])
        self.assertIsNone(current["completed_revisions"])
        self.assertIsNone(current["total_revisions"])

    def test_changed_target_with_unfinished_job_exposes_missing_maintenance_permission(self):
        self.grant()
        first = self.client.post(
            ROOT + "/reindex", headers=AUTHORIZATION, json=self.request(self.inspect())
        ).json()
        self.scope = replace(self.scope, embedding_target_digest="sha256:" + "e" * 64)
        current = self.inspect()
        self.assertEqual(current["state"], "permission_needed")
        self.assertEqual(current["job_id"], first["job_id"])
        self.assertTrue(current["needs_reindex"])
        self.assertFalse(current["can_reindex"])
        self.assertEqual(
            self.client.post(
                ROOT + "/reindex", headers=AUTHORIZATION, json=self.request(current)
            ).status_code,
            409,
        )

    def test_competing_job_after_inspection_requires_fresh_review(self):
        self.grant()
        body = self.request(self.inspect())
        competing = []

        def complete(authorization, require_maintenance_authorization):
            require_maintenance_authorization(self.scope)
            competing.append(
                self.service._job_custody.create_job(
                    route=authorization, promoted=None, now=self.service._now()
                )
            )
            return authorization

        self.service._planner.complete_authorization_route = complete
        result = self.client.post(ROOT + "/reindex", headers=AUTHORIZATION, json=body)
        self.assertEqual(result.status_code, 409, result.text)
        self.assertEqual(self.inspect()["job_id"], competing[0].job_id)
        self.runtime.wake.assert_not_called()

    def test_unknown_effect_is_visible_and_blocks_reindex(self):
        self.grant()
        response = self.client.post(
            ROOT + "/reindex", headers=AUTHORIZATION, json=self.request(self.inspect())
        )
        self.assertEqual(response.status_code, 200, response.text)
        started = response.json()
        worker = _MaintenanceHarness(home=self.home, current_revision=1)
        worker.fail_next_execute = True
        attempted = worker.run_once()
        self.assertEqual((attempted.job_id, attempted.state), (started["job_id"], "retry"))
        worker.unknown_on_recovery = True
        recovered = worker.run_once()
        self.assertEqual(
            (recovered.job_id, recovered.state), (started["job_id"], "outcome_unknown")
        )
        self.assertEqual(
            [request["phase"] for request in worker.requests], ["execute", "recover_receipt"]
        )
        frozen = self.inspect()
        self.assertEqual(frozen["state"], "outcome_unknown")
        self.assertFalse(frozen["can_reindex"])
        self.assertEqual(frozen["job_id"], started["job_id"])
        self.assertEqual(
            self.client.post(
                ROOT + "/reindex", headers=AUTHORIZATION, json=self.request(frozen)
            ).status_code,
            409,
        )
