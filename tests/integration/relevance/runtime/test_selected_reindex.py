"""Confirmed HTTP rebuilds with actual Local Vector and selected Core storage."""

import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.server.features.relevance_federation.composition import (
    AppRelevanceFederationEndpoint,
)
from branespace.data_layer.sqlite.database.manager import database_path
from tests.integration.relevance.federation.test_http import AUTHORIZATION, _route_app
from tests.integration.relevance.runtime import test_selected_planner as planner
from tests.integration.relevance.runtime import test_selected_worker as worker
from tests.integration.relevance.runtime import test_selected_worker_recovery as recovery
from tests.integration.relevance.runtime import test_selected_worker_reporting as reporting
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

ROOT = "/api/v1/relevance-federations/indexes"


class SelectedReindexContract:
    arrange = worker.SelectedWorkerContract.arrange
    message = worker.SelectedWorkerContract.message
    prepare = worker.SelectedWorkerContract.prepare
    route = worker.SelectedWorkerContract.route
    authorize = worker.SelectedWorkerContract.authorize
    start = worker.SelectedWorkerContract.start
    finish = worker.SelectedWorkerContract.finish
    failure = reporting.SelectedWorkerReportingContract.failure
    frozen = recovery.SelectedWorkerRecoveryContract.frozen
    restart = reporting.SelectedWorkerReportingContract.restart
    revoke = worker.SelectedWorkerContract.revoke

    def upgrade_model(self, transform=lambda source: source):
        self.upgrade_participant(
            planner.embedding.FIXTURE_PROVIDER_PLUGIN_ID,
            "model_embedding_provider",
            runtime_path="runtime.py",
            transform=transform,
        )

    def upgrade_participant(
        self, plugin_id, directory, *, runtime_path=None, transform=lambda source: source
    ):
        self.composition.query_service._settlement_recovery.stop()
        asyncio.run(self.mounted.stop())
        path = self.catalog / directory / "plugin.json"
        manifest = json.loads(path.read_text())
        major, minor, release = manifest["version"].split(".")
        manifest["version"] = f"{major}.{minor}.{int(release) + 1}"
        path.write_text(json.dumps(manifest))
        if runtime_path is not None:
            runtime = path.parent / runtime_path
            runtime.write_text(transform(runtime.read_text()) + "\n# Synthetic provider upgrade\n")
        values = dict(
            home=self.home,
            plugin_id=plugin_id,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        planner.install_plugin(plugin_source_roots=(self.catalog,), **values)
        planner.enable_plugin(**values)
        activated = planner.activate_plugin(plugin_source_roots=(self.catalog,), **values)
        self.assertTrue(activated.activated, activated.failure_code)
        loading = planner.load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.catalog,), storage_provider=self.storage
        )
        self.mounted = planner.mount_plugin_runtime(
            home=self.home, source_roots=(self.catalog,), loading_result=loading
        )
        mounted = self.mounted
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        self.composition = planner.create_production_relevance_composition(
            app_home=self.home, plugin_source_roots=(self.catalog,), mounted_runtime=mounted
        )
        self.addCleanup(self.composition.query_service._settlement_recovery.stop)
        self.planner = self.composition.maintenance_authorization_ceremony._planner
        self.resolver = self.planner._resolve_embedding_preplan.__self__
        endpoint = AppRelevanceFederationEndpoint(
            query_service=self.composition.query_service,
            maintenance_runtime=self.composition.maintenance_runtime,
            maintenance_authorization_ceremony=self.composition.maintenance_authorization_ceremony,
        )
        self.client = self.enterContext(TestClient(_route_app(endpoint)))
        if plugin_id == planner.VECTOR:
            self.assertEqual(
                self.route()["reason_code"], "relevance.maintenance.settings_release_stale"
            )
            self.settings = planner.replace_plugin_settings(
                home=self.home,
                plugin_source_roots=(self.catalog,),
                plugin_id=plugin_id,
                settings=self.settings.settings,
                expected_revision=self.settings.revision,
                command_origin="local.cli",
                storage_provider=self.storage,
            )

    def authorize_current(self):
        route = self.route()
        missing = route.get("embedding_permission")
        if missing is not None:
            response = self.client.post(
                planner.API + "/embedding-authorizations/grant",
                headers=AUTHORIZATION,
                json={
                    "source_plugin_id": planner.MESSAGE_SOURCE_PLUGIN_ID,
                    "authority_scope_digest": missing["authority_scope_digest"],
                    "embedding_binding_digest": missing["binding_digest"],
                    "authorize_exact_scope": True,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            route = self.route()
        self.assertIn(route["state"], ("permission_needed", "authorized"), route)
        if route["state"] == "permission_needed":
            response = self.client.post(
                planner.API + "/maintenance-authorizations/grant",
                headers=AUTHORIZATION,
                json={
                    "source_plugin_id": planner.MESSAGE_SOURCE_PLUGIN_ID,
                    "authority_scope_digest": route["authority_scope_digest"],
                    "authorize_exact_scope": True,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.route()["state"], "authorized")
        (source,), records = self.planner.source_catalogs()
        return self.planner.prepare_authorization_route(
            source=source, records=records.get(source.source_plugin_id, ()), generation=None
        )

    def index_client(self):
        endpoint = AppRelevanceFederationEndpoint(
            query_service=None, maintenance_runtime=self.composition.maintenance_runtime
        )
        return self.enterContext(TestClient(_route_app(endpoint)))

    def inspect(self, client):
        result = client.get(ROOT, headers=AUTHORIZATION)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        (index,) = result.json()["indexes"]
        return index

    def confirm(self, client, index):
        return client.post(
            ROOT + "/reindex",
            headers=AUTHORIZATION,
            json={
                "source_plugin_id": index["source_plugin_id"],
                "confirmation_digest": index["confirmation_digest"],
                "confirmed": True,
            },
        )

    def test_confirmed_full_rebuild_retains_old_promotion_until_new_worker_finishes(self):
        service, authorization = self.start()
        self.finish(service, authorization)
        client = self.index_client()
        before = self.inspect(client)
        self.assertEqual(before["state"], "ready", before)
        self.assertTrue(before["can_reindex"], before)
        self.assertFalse(before["needs_reindex"], before)
        original = service.read_recovery_record(before["job_id"])
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        response = self.confirm(client, before)
        self.assertEqual(response.status_code, 200, response.text)
        queued = response.json()
        self.assertNotEqual(queued["job_id"], original.job_id)
        current = service.read_recovery_record(queued["job_id"])
        self.assertIsNone(current.authorization.target_generation.base_generation_digest)
        self.assertEqual(service.read_recovery_record(original.job_id), original)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.relevance_projections.get_promoted_for_route(
                    original.maintenance_route_digest
                ),
                original,
            )
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.assertEqual(self.inspect(client)["job_id"], current.job_id)
        self.assertEqual(self.confirm(client, before).status_code, 409)
        self.finish(service, authorization, calls=2)
        after = self.inspect(client)
        self.assertEqual(after["state"], "ready", after)
        self.assertEqual(after["job_id"], current.job_id)
        historical = service.read_recovery_record(original.job_id)
        self.assertEqual(historical.authorization, original.authorization)
        self.assertEqual(historical.ranking_descriptor, original.ranking_descriptor)

    def test_compatible_model_upgrade_preserves_base_and_embeds_only_later_material(self):
        service, authorization = self.start()
        self.finish(service, authorization)
        original = service.read_recovery_record(self.inspect(self.index_client())["job_id"])
        self.upgrade_model()
        authorization = self.authorize_current()
        service = self.composition.maintenance_runtime.service
        index = self.inspect(self.client)
        self.assertEqual(index["state"], "ready", index)
        self.assertFalse(index["needs_reindex"], index)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.message(self.focus, text="Synthetic later material after compatible upgrade")
        reconciled = service.reconcile()
        self.assertEqual((reconciled.created, reconciled.unavailable), (1, 0), reconciled)
        invoke = worker.worker_protocol._invoke_presealed_model_embedding
        inputs = []

        def capture_inputs(**values):
            inputs.append(
                tuple(item["text"] for item in values["material_inputs"])
                if values.get("material_inputs") is not None
                else tuple(values["text_inputs"])
            )
            return invoke(**values)

        with patch.object(
            worker.worker_protocol, "_invoke_presealed_model_embedding", capture_inputs
        ):
            self.finish(service, authorization, calls=2)
        self.assertEqual(inputs, [("Synthetic later material after compatible upgrade",)])
        current = service.read_recovery_record(self.inspect(self.client)["job_id"])
        self.assertEqual(
            current.authorization.target_generation.base_generation_digest,
            original.as_promoted_base_generation().digest,
        )
        self.assertEqual(
            service.read_recovery_record(original.job_id).authorization, original.authorization
        )

    def test_missing_historical_artifact_does_not_offer_rebuild_or_replay_work(self):
        service, authorization = self.start()
        self.finish(service, authorization)
        index = self.inspect(self.index_client())
        original = service.read_recovery_record(index["job_id"])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            activation = next(
                event
                for event in session.events.list_events_by_type(
                    event_types=("kernel.plugin.activation.succeeded",)
                )
                if event.payload["plugin_id"] == planner.embedding.FIXTURE_PROVIDER_PLUGIN_ID
            )
        artifact = verify_plugin_runtime_artifact_stage(
            app_home=self.home,
            plugin_id=planner.embedding.FIXTURE_PROVIDER_PLUGIN_ID,
            runtime_artifact_revision=activation.payload["runtime_artifact_revision"],
        )
        self.upgrade_model()
        artifact.root_path.chmod(0o700)
        artifact.root_path.rename(self.home / "missing-historical-stage")
        service = self.composition.maintenance_runtime.service
        self.assertEqual(self.route()["state"], "unavailable")
        current = self.inspect(self.client)
        self.assertFalse(current["needs_reindex"], current)
        self.assertFalse(current["can_reindex"], current)
        self.assertEqual(self.confirm(self.client, index).status_code, 409)
        self.assertEqual(service.reconcile().created, 0)
        self.assertEqual(service.read_recovery_record(original.job_id), original)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_changed_preprocessing_waits_for_explicit_rebuild_and_uses_no_old_base(self):
        service, authorization = self.start()
        self.finish(service, authorization)
        original = service.read_recovery_record(self.inspect(self.index_client())["job_id"])
        self.upgrade_model(
            lambda source: source.replace(
                planner.embedding.FIXTURE_DOCUMENT_PREPROCESSING_ID,
                "fixture.changed.document.preprocessing.v2",
            )
        )
        authorization = self.authorize_current()
        service = self.composition.maintenance_runtime.service
        index = self.inspect(self.client)
        self.assertEqual(index["state"], "needs_reindex", index)
        self.assertTrue(index["needs_reindex"], index)
        self.assertTrue(index["can_reindex"], index)
        self.assertEqual(index["total_revisions"], original.checkpoint.target_corpus_revision)
        self.assertIsNone(index["completed_revisions"])
        self.assertEqual(service.reconcile().created, 0)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.assertEqual(service.read_recovery_record(original.job_id), original)
        response = self.confirm(self.client, index)
        self.assertEqual(response.status_code, 200, response.text)
        current = service.read_recovery_record(response.json()["job_id"])
        self.assertIsNone(current.authorization.target_generation.base_generation_digest)
        self.finish(service, authorization, calls=2)
        self.assertEqual(self.inspect(self.client)["state"], "ready")
        self.assertEqual(
            service.read_recovery_record(original.job_id).authorization, original.authorization
        )

    def assert_compatible_participant_upgrade(self, plugin_id, directory, *, runtime_path=None):
        service, authorization = self.start()
        self.finish(service, authorization)
        original = service.read_recovery_record(self.inspect(self.index_client())["job_id"])
        self.upgrade_participant(plugin_id, directory, runtime_path=runtime_path)
        self.assertEqual(self.route()["state"], "permission_needed")
        authorization = self.authorize_current()
        service = self.composition.maintenance_runtime.service
        result = service.reconcile()
        self.assertEqual((result.created, result.unavailable), (1, 0), result)
        self.finish(service, authorization)
        index = self.inspect(self.client)
        self.assertEqual(index["state"], "ready", index)
        self.assertFalse(index["needs_reindex"], index)
        current = service.read_recovery_record(index["job_id"])
        self.assertNotEqual(current.job_id, original.job_id)
        self.assertNotEqual(current.maintenance_route_digest, original.maintenance_route_digest)
        self.assertEqual(
            current.authorization.target_generation.base_generation_digest,
            original.as_promoted_base_generation().digest,
        )
        self.assertEqual(
            current.ranking_descriptor.vector_space_digest,
            original.ranking_descriptor.vector_space_digest,
        )
        self.assertEqual(
            current.ranking_descriptor.projection_space_digest,
            original.ranking_descriptor.projection_space_digest,
        )
        self.assertEqual(
            service.read_recovery_record(original.job_id).authorization, original.authorization
        )

    def test_compatible_source_release_uses_fresh_job_and_grant_without_model_call(self):
        self.assert_compatible_participant_upgrade(
            planner.MESSAGE_SOURCE_PLUGIN_ID, "core.conversations"
        )

    def test_compatible_indexing_release_uses_fresh_job_and_grant_without_model_call(self):
        self.assert_compatible_participant_upgrade(
            planner.VECTOR,
            "relevance.local_vector",
            runtime_path="relevance_local_vector/runtime.py",
        )

    def test_revocation_after_review_prevents_job_creation(self):
        service, authorization = self.start()
        self.finish(service, authorization)
        client = self.index_client()
        index = self.inspect(client)
        original = service.read_recovery_record(index["job_id"])
        create = service._job_custody.create_job
        interventions = []

        def revoke_before_creation(**values):
            self.revoke(authorization)
            interventions.append(True)
            return create(**values)

        with patch.object(service._job_custody, "create_job", revoke_before_creation):
            result = self.confirm(client, index)
        self.assertEqual(interventions, [True])
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(service.read_recovery_record(original.job_id), original)
        self.assertEqual(self.inspect(client)["state"], "permission_needed")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.relevance_projections.get_latest_for_source(
                    source_plugin_id=planner.MESSAGE_SOURCE_PLUGIN_ID
                ),
                original,
            )
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_lost_start_reply_is_visible_after_refresh_and_cannot_create_a_second_job(self):
        service, authorization = self.start()
        self.finish(service, authorization)
        client = self.index_client()
        index = self.inspect(client)
        create = service._job_custody.create_job
        queued = []

        def lose_reply(**values):
            queued.append(create(**values))
            raise ConnectionError("Synthetic lost rebuild start reply")

        with patch.object(service._job_custody, "create_job", lose_reply):
            result = self.confirm(client, index)
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(len(queued), 1)
        self.assertEqual(self.inspect(client)["job_id"], queued[0].job_id)
        self.assertEqual(self.confirm(client, index).status_code, 409)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.finish(self.restart(service), authorization, calls=2)
        self.assertEqual(self.inspect(client)["job_id"], queued[0].job_id)

    def test_uncertain_work_cannot_be_bypassed_by_reindex(self):
        service, _authorization, record, failure = self.frozen()
        client = self.index_client()
        index = self.inspect(client)
        self.assertEqual(index["state"], "outcome_unknown", index)
        self.assertFalse(index["can_reindex"], index)
        with patch.object(
            service._job_custody, "create_job", side_effect=AssertionError("frozen source")
        ):
            response = self.confirm(client, index)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(service.read_recovery_record(record.job_id), record)
        self.assertEqual(self.failure(record), failure)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_foreign_history_cannot_inspect_or_start_reindex(self):
        service, authorization = self.start()
        self.finish(service, authorization)
        client = self.index_client()
        index = self.inspect(client)
        original = service.read_recovery_record(index["job_id"])
        from uuid import uuid4

        foreign = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with patch.object(service._storage, "_history", foreign):
            self.assertEqual(client.get(ROOT, headers=AUTHORIZATION).status_code, 503)
            self.assertEqual(self.confirm(client, index).status_code, 503)
        self.assertEqual(service.read_recovery_record(original.job_id), original)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])


class SQLiteSelectedReindexTests(SelectedReindexContract, unittest.TestCase):
    setUp = reporting.SQLiteSelectedWorkerReportingTests.setUp


class PostgreSQLSelectedReindexTests(SelectedReindexContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))
