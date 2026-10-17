"""Actual Local Vector planner and model metadata on selected Core storage."""

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.relevance_federation.composition import (
    AppRelevanceFederationEndpoint,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.settings.commands import (
    PluginSettingsCommandValidationError,
    replace_plugin_settings,
)
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.mount import mount_plugin_runtime
from branespace.app.services.relevance.maintenance.authorization import (
    require_relevance_host_projection_maintenance_authorization,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceEmbeddingPermissionNeeded,
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.runtime.production import (
    create_production_relevance_composition,
)
from branespace.app.services.relevance.runtime.query_recovery import (
    prepare_query_recovery_revalidation,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.custody.test_selected_sources import SelectedSourcesContract
from tests.integration.relevance.federation.test_http import AUTHORIZATION, _route_app
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.support.models import embedding_provider as embedding

VECTOR = "ai.branespace.relevance.local_vector"
API = "/api/v1/relevance-federations"


class SelectedPlannerContract:
    arrange = SelectedSourcesContract.arrange
    message = SelectedSourcesContract.message

    def prepare(self, *, text_only_source=False):
        plugin_root = os.environ.get("BRANESPACE_RELEVANCE_PLUGIN_ROOT")
        if not plugin_root:
            self.skipTest("requires explicit real relevance.local_vector source")
        self.arrange()
        self.message(self.focus, text="Synthetic private planner input")
        self.catalog = self.home / "catalog"
        embedding._copy_contract_steward(self.catalog)
        self.call_log = self.home / "embedding-calls.log"
        original = embedding._provider_runtime_source

        def unit_provider(**values):
            return original(**values).replace(
                'values = (float(index + 1), float(len(block["text"])), purpose_value, 1.0)',
                "values = (1.0, 0.0, 0.0, 0.0)",
            )

        with (
            patch.object(embedding, "FIXTURE_NORMALIZATION", "unit_l2"),
            patch.object(embedding, "_provider_runtime_source", unit_provider),
        ):
            embedding._write_provider_plugin(
                self.catalog, provider_call_log_path=self.call_log, behavior="valid"
            )
        core = Path(__file__).resolve().parents[4] / "plugins"
        for name in ("core.conversations", "core.artifacts", "core.relevance"):
            shutil.copytree(core / name, self.catalog / name)
        shutil.copytree(
            Path(plugin_root) / "relevance.local_vector",
            self.catalog / "relevance.local_vector",
            ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "node_modules"),
        )
        if text_only_source:
            manifest = self.catalog / "core.conversations" / "plugin.json"
            payload = json.loads(manifest.read_text())
            payload["semantic_facets"] = [
                item for item in payload["semantic_facets"] if item["facet_id"] == "message.text"
            ]
            manifest.write_text(json.dumps(payload, indent=2) + "\n")
        for plugin_id in (embedding.FIXTURE_PROVIDER_PLUGIN_ID, VECTOR, MESSAGE_SOURCE_PLUGIN_ID):
            values = dict(
                home=self.home,
                plugin_id=plugin_id,
                command_origin="local.cli",
                storage_provider=self.storage,
            )
            install_plugin(plugin_source_roots=(self.catalog,), **values)
            enable_plugin(**values)
            result = activate_plugin(plugin_source_roots=(self.catalog,), **values)
            self.assertTrue(result.activated, result.failure_code)
        self.settings = replace_plugin_settings(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            plugin_id=VECTOR,
            settings={
                "embedding_target": {
                    "provider_id": embedding.FIXTURE_PROVIDER_ID,
                    "model_id": embedding.FIXTURE_MODEL_ID,
                }
            },
            expected_revision=None,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        loading = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.catalog,), storage_provider=self.storage
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.catalog,), loading_result=loading
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.composition = create_production_relevance_composition(
            app_home=self.home, plugin_source_roots=(self.catalog,), mounted_runtime=self.mounted
        )
        self.addCleanup(self.composition.query_service._settlement_recovery.stop)
        self.planner = self.composition.maintenance_authorization_ceremony._planner
        self.resolver = self.planner._resolve_embedding_preplan.__self__
        endpoint = AppRelevanceFederationEndpoint(
            query_service=self.composition.query_service,
            maintenance_authorization_ceremony=self.composition.maintenance_authorization_ceremony,
        )
        self.client = self.enterContext(TestClient(_route_app(endpoint)))

    def route(self):
        response = self.client.get(API + "/maintenance-authorizations", headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        (route,) = response.json()["routes"]
        return route

    def authorize(self):
        route = self.route()
        self.assertIn("embedding_permission", route, route)
        missing = route["embedding_permission"]
        response = self.client.post(
            API + "/embedding-authorizations/grant",
            headers=AUTHORIZATION,
            json={
                "source_plugin_id": MESSAGE_SOURCE_PLUGIN_ID,
                "authority_scope_digest": missing["authority_scope_digest"],
                "embedding_binding_digest": missing["binding_digest"],
                "authorize_exact_scope": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        route = self.route()
        self.assertEqual(route["state"], "permission_needed", route)
        response = self.client.post(
            API + "/maintenance-authorizations/grant",
            headers=AUTHORIZATION,
            json={
                "source_plugin_id": MESSAGE_SOURCE_PLUGIN_ID,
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

    def require_maintenance(self, scope):
        with self.resolver._storage.open(readonly=True) as storage, storage.snapshot():
            require_relevance_host_projection_maintenance_authorization(
                authority_scope=scope, storage=storage
            )

    def complete(self, authorization):
        return self.planner.complete_authorization_route(
            authorization=authorization, require_maintenance_authorization=self.require_maintenance
        )

    def revalidate(self, authorization):
        return self.resolver._revalidate_embedding_preplan(
            sealed_route=authorization.sealed_route,
            source_coordinate=authorization.source_coordinate,
            generation=authorization.generation,
            embedding_preplan=authorization.embedding_preplan,
        )

    def test_actual_planner_inspection_reaches_exact_model_permission_on_selected_storage(self):
        self.prepare()
        route = self.route()
        self.assertEqual(
            route["reason_code"], "relevance.maintenance.embedding_permission_needed", route
        )
        self.assertEqual(
            route["embedding_permission"]["provider_id"], embedding.FIXTURE_PROVIDER_ID
        )
        self.assertFalse(self.call_log.exists(), "inspection performed an embedding")

    def test_exact_http_grants_allow_real_ranking_and_private_source_count_without_embedding(self):
        self.prepare()
        authorization = self.authorize()
        prepared = self.complete(authorization)
        self.assertEqual(prepared.provider_plan.activated_provider.plugin_id, VECTOR)
        self.assertEqual(
            prepared.provider_plan.document_embedding_child.binding.provider_id,
            embedding.FIXTURE_PROVIDER_ID,
        )
        with self.resolver._storage.open(readonly=True) as storage, storage.snapshot():
            self.assertEqual(storage.source.messages.count(), 1)
        self.assertFalse(self.call_log.exists(), "planning performed an embedding")

    def test_ranking_construction_and_revalidation_receive_selected_storage_capabilities(self):
        self.prepare()
        authorization = self.authorize()
        requests = []
        invoke = self.resolver._invoke_planner

        def observe(facet, request):
            requests.append(request)
            return invoke(facet, request)

        with patch.object(self.resolver, "_invoke_planner", observe):
            prepared = self.complete(authorization)
            self.resolver._revalidate_ranking(
                sealed_route=authorization.sealed_route,
                source_coordinate=authorization.source_coordinate,
                generation=authorization.generation,
                expected_descriptor=prepared.provider_plan.ranking_descriptor,
                expected_target_digest=prepared.provider_plan.embedding_target_digest,
                expected_binding_digest=prepared.provider_plan.embedding_binding_digest,
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            supported = session.message_vectors.native_index_capabilities()
        # The ordinary Conversations source also declares image facets. Its
        # complete mixed-facet Job must not inherit a text-only native profile.
        facets = tuple(
            item.facet_id for item in authorization.source_coordinate.facet_set.declarations
        )
        if facets != ("message.text",):
            supported = ()
        ranked = [
            request for request in requests if request.phase.value != "select_embedding_target"
        ]
        self.assertEqual(
            {request.phase.value for request in ranked}, {"describe_ranking", "revalidate_ranking"}
        )
        self.assertTrue(all(request.storage_index_capabilities == supported for request in ranked))
        self.assertFalse(self.call_log.exists(), "capability inspection performed an embedding")
        self.planner_requests = tuple(ranked)

    def test_resaving_settings_invalidates_preplan_without_embedding(self):
        self.prepare()
        authorization = self.authorize()
        replace_plugin_settings(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            plugin_id=VECTOR,
            settings=self.settings.settings,
            expected_revision=self.settings.revision,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        with self.assertRaises(ValueError):
            self.revalidate(authorization)
        self.assertFalse(self.call_log.exists())

    def test_selected_settings_reject_unknown_model_without_replacing_saved_selection(self):
        self.prepare()
        with self.assertRaises(PluginSettingsCommandValidationError):
            replace_plugin_settings(
                home=self.home,
                plugin_source_roots=(self.catalog,),
                plugin_id=VECTOR,
                settings={
                    "embedding_target": {
                        "provider_id": embedding.FIXTURE_PROVIDER_ID,
                        "model_id": "unknown",
                    }
                },
                expected_revision=self.settings.revision,
                command_origin="local.cli",
                storage_provider=self.storage,
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.settings.get(plugin_id=VECTOR).revision, self.settings.revision
            )
        self.assertFalse(self.call_log.exists())

    def test_revoked_model_grant_invalidates_retained_metadata_and_recovery_guard(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver._embedding_bindings.scope():
            selected = self.revalidate(authorization)
            guard = prepare_query_recovery_revalidation(
                resolver=self.resolver,
                sealed_route=authorization.sealed_route,
                selected=selected,
                maintenance_scope=authorization.maintenance_authority_scope,
            )
            self.assertIsNotNone(guard)
            guard()
            with self.storage.session() as session, session.transaction() as transaction:
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions, events=session.events, transactions=session
                ).revoke_in_current_transaction(
                    scope=transaction,
                    caller_plugin_id=VECTOR,
                    capability_name=MODEL_EMBED_CAPABILITY_NAME,
                    risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
                    authority_scope_schema_id=selected.authority_scope.schema_id,
                    authority_scope_digest=selected.authority_scope.digest,
                    actor_id=None,
                )
            with self.assertRaises(RelevanceEmbeddingPermissionNeeded):
                self.revalidate(authorization)
            with self.assertRaises(RelevanceEmbeddingPermissionNeeded):
                guard()
        self.assertFalse(self.call_log.exists())

    def test_model_disable_invalidates_retained_plan(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver._embedding_bindings.scope():
            self.revalidate(authorization)
            disable_plugin(
                home=self.home,
                plugin_id=embedding.FIXTURE_PROVIDER_PLUGIN_ID,
                command_origin="local.cli",
                storage_provider=self.storage,
            )
            with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
                self.complete(authorization)
        self.assertFalse(self.call_log.exists())

    def test_planner_owner_cannot_adopt_different_history(self):
        self.prepare()
        history = self.resolver._storage._history
        history_id = str(uuid4())
        self.resolver._storage._history = replace(
            history,
            history_id=history_id,
            identity=replace(history.identity, history_id=history_id),
        )
        self.assertEqual(self.route()["reason_code"], "relevance.maintenance.route_unavailable")
        self.assertFalse(self.call_log.exists())


class SQLiteSelectedPlannerTests(SelectedPlannerContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()


class PostgreSQLSelectedPlannerTests(SelectedPlannerContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))

    def test_history_enrollment_invalidates_mounted_planner_before_new_authority(self):
        self.prepare()
        self.enroll()
        response = self.client.get(API + "/maintenance-authorizations", headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertFalse(self.call_log.exists())
