"""Actual Local Vector planner and model metadata on selected Core storage."""

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import call, patch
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
    observe_maintenance_authorization,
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
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorIndexCapability
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.custody.test_selected_sources import SelectedSourcesContract
from tests.integration.relevance.federation.test_http import AUTHORIZATION, _route_app
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.support.models import embedding_provider as embedding

from .planner_inputs import PlannerStageInputsContract

VECTOR = "ai.branespace.relevance.local_vector"
API = "/api/v1/relevance-federations"


class SelectedPlannerContract(PlannerStageInputsContract):
    arrange = SelectedSourcesContract.arrange
    message = SelectedSourcesContract.message

    def prepare(self, *, text_only_source=False, native_vector_layouts=None):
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
            app_home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
            native_vector_layouts=native_vector_layouts,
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

    def require_maintenance(self, scope, *, storage=None):
        with self.resolver._storage.read() if storage is None else nullcontext(storage) as storage:
            return observe_maintenance_authorization(authority_scope=scope, storage=storage)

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

    def select_preplan(self, authorization):
        return self.resolver.resolve_embedding_preplan(
            source=authorization.source,
            sealed_route=authorization.sealed_route,
            source_coordinate=authorization.source_coordinate,
            generation=authorization.generation,
        )

    def test_selection_request_change_replans_and_scope_exit_forgets_result(self):
        self.prepare()
        authorization = self.authorize()
        with patch.object(
            self.resolver, "_invoke_planner", wraps=self.resolver._invoke_planner
        ) as invoke:
            with self.resolver._embedding_bindings.scope():
                original = self.select_preplan(authorization)
                self.assertEqual(self.select_preplan(authorization), original)
                self.assertEqual(invoke.call_count, 1)
                changed = replace(authorization, generation=authorization.generation + 1)
                next_generation = self.select_preplan(changed)
                self.assertNotEqual(next_generation.selection_digest, original.selection_digest)
                self.assertEqual(self.select_preplan(changed), next_generation)
                self.assertEqual(invoke.call_count, 2)
            with self.resolver._embedding_bindings.scope():
                self.assertEqual(self.select_preplan(changed), next_generation)
                self.assertEqual(invoke.call_count, 3)
        self.assertFalse(self.call_log.exists())

    def test_reused_selection_observes_revoked_model_grant(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver._embedding_bindings.scope():
            selected = self.select_preplan(authorization)
            authority = selected.document_embedding_child.authority_scope
            with self.storage.session() as session, session.transaction() as transaction:
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions, events=session.events, transactions=session
                ).revoke_in_current_transaction(
                    scope=transaction,
                    caller_plugin_id=VECTOR,
                    capability_name=MODEL_EMBED_CAPABILITY_NAME,
                    risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope_digest=authority.digest,
                    actor_id=None,
                )
            with self.assertRaises(RelevanceEmbeddingPermissionNeeded):
                self.select_preplan(authorization)
        self.assertFalse(self.call_log.exists())

    def test_reused_selection_observes_changed_settings(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver._embedding_bindings.scope():
            self.select_preplan(authorization)
            replace_plugin_settings(
                home=self.home,
                plugin_source_roots=(self.catalog,),
                plugin_id=VECTOR,
                settings=self.settings.settings,
                expected_revision=self.settings.revision,
                command_origin="local.cli",
                storage_provider=self.storage,
            )
            with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
                self.select_preplan(authorization)
        self.assertFalse(self.call_log.exists())

    def test_reused_selection_observes_disabled_embedding_provider(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver._embedding_bindings.scope():
            self.select_preplan(authorization)
            disable_plugin(
                home=self.home,
                plugin_id=embedding.FIXTURE_PROVIDER_PLUGIN_ID,
                command_origin="local.cli",
                storage_provider=self.storage,
            )
            with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
                self.select_preplan(authorization)
        self.assertFalse(self.call_log.exists())

    def test_retained_preplan_and_recovery_checks_each_acquire_one_snapshot(self):
        from branespace.app.services.relevance.runtime import embedding_plans, planner_facts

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
            with (
                self._track_planner_reads() as (_, reads),
                patch.object(
                    planner_facts,
                    "configuration_facts_for_session",
                    wraps=planner_facts.configuration_facts_for_session,
                ) as acquisitions,
                patch.object(
                    embedding_plans,
                    "resolve_projection_embedding_binding",
                    side_effect=AssertionError("retained check invoked model metadata"),
                ),
                patch.object(
                    self.resolver,
                    "_invoke_planner",
                    side_effect=AssertionError("retained check invoked a planner"),
                ),
            ):

                def assert_fresh_snapshot(number):
                    self.assertEqual(len(reads), number)
                    session = reads[-1].source.session
                    self.assertEqual(
                        acquisitions.call_args_list,
                        [
                            call(session, plugin_ids=(VECTOR,)),
                            call(session, plugin_ids=(embedding.FIXTURE_PROVIDER_PLUGIN_ID,)),
                        ],
                    )
                    acquisitions.reset_mock()

                self.assertEqual(self.revalidate(authorization), selected)
                assert_fresh_snapshot(1)
                guard()
                assert_fresh_snapshot(2)
                self.assertIsNot(reads[0], reads[1])
        self.assertFalse(self.call_log.exists())

    def test_cold_preplan_metadata_runs_after_host_snapshot_closes(self):
        from branespace.app.services.relevance.runtime import embedding_plans

        self.prepare()
        authorization = self.authorize()
        read = self.resolver._storage.read
        metadata = embedding_plans.resolve_projection_embedding_binding
        active = reads = 0

        @contextmanager
        def tracked_read():
            nonlocal active, reads
            reads += 1
            with read() as storage:
                active += 1
                try:
                    yield storage
                finally:
                    active -= 1

        def outside_snapshot(**values):
            self.assertEqual(active, 0, "provider metadata ran inside the host snapshot")
            return metadata(**values)

        with (
            self.resolver._embedding_bindings.scope(),
            patch.object(self.resolver._storage, "read", tracked_read),
            patch.object(embedding_plans, "resolve_projection_embedding_binding", outside_snapshot),
        ):
            first = self.revalidate(authorization)
            self.assertEqual(reads, 2, "provider dependencies and grant need one owner")
            self.assertEqual(self.revalidate(authorization), first)
            self.assertEqual(reads, 3)
        self.assertEqual(active, 0)
        self.assertFalse(self.call_log.exists())

    def test_plan_completion_shares_grant_size_and_capability_snapshot(self):
        self.prepare()
        authorization = self.authorize()
        # Exercise ownership of inert capability facts. Managed fixtures need
        # not admit native indexes; their eligibility is a separate contract.
        self.resolver._native_vector_layouts = object()
        with self.resolver._storage.read() as storage:
            vector_store_type = type(storage.source.session.message_vectors)
        read = self.resolver._storage.read
        cardinality = self.resolver._source_item_upper_bound
        invoke = self.resolver._invoke_planner
        active, reads = [], []
        checked, capability_reads, ranked = [], [], []

        @contextmanager
        def observed_read():
            with read() as storage:
                self.assertFalse(active, "completion nested another host snapshot")
                active.append(storage)
                reads.append(storage)
                try:
                    yield storage
                finally:
                    active.pop()

        def authorize(scope, *, storage=None):
            if storage is None:
                self.assertFalse(active)
            else:
                self.assertIs(storage, active[-1])
            checked.append(storage)
            self.require_maintenance(scope, storage=storage)

        def count(**values):
            self.assertIs(values["storage"], checked[-1])
            self.assertIs(values["storage"], active[-1])
            return cardinality(**values)

        def outside_snapshot(facet, request):
            self.assertFalse(active, "provider planner ran inside a host snapshot")
            ranked.append(request)
            return invoke(facet, request)

        def capability_snapshot(store):
            self.assertIs(store, active[-1].source.session.message_vectors)
            capability_reads.append(store)
            return ()

        with self.resolver._embedding_bindings.scope():
            self.revalidate(authorization)
            with (
                patch.object(self.resolver._storage, "read", observed_read),
                patch.object(self.resolver, "_source_item_upper_bound", count),
                patch.object(self.resolver, "_invoke_planner", outside_snapshot),
                patch.object(vector_store_type, "native_index_capabilities", capability_snapshot),
            ):
                for iteration in range(2):
                    result = self.planner.complete_authorization_route(
                        authorization=authorization,
                        require_maintenance_authorization=authorize,
                    )
                    self.assertEqual(result.provider_plan.activated_provider.plugin_id, VECTOR)
                    self.assertEqual(len(reads), 2 * (iteration + 1))
                    self.assertEqual(len(checked), 2 * (iteration + 1))
                    self.assertEqual(len(capability_reads), iteration + 1)
                    self.assertEqual(len(ranked), 1, "identical pure ranking was rebuilt")
        self.assertIsNot(checked[0], checked[2], "a later completion reused prior facts")
        self.assertFalse(self.call_log.exists())

    def _revoke_maintenance(self, authorization):
        grant = authorization.maintenance_authority_scope.grant
        with self.storage.session() as session:
            return ScopedPermissionGrantService(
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

    def test_completion_denies_revoked_maintenance_before_source_count(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver._embedding_bindings.scope():
            self.complete(authorization)
            self._revoke_maintenance(authorization)
            with (
                patch.object(self.resolver, "_source_item_upper_bound") as count,
                patch.object(self.resolver, "_invoke_planner") as invoke,
                self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
            ):
                self.complete(authorization)
            count.assert_not_called()
            invoke.assert_not_called()
        self.assertFalse(self.call_log.exists())

    def test_completion_withholds_ranking_when_grant_changes_after_source_count(self):
        from branespace.app.services.relevance.runtime import production

        self.prepare()
        authorization = self.authorize()
        prepare = production.prepare_provider_plan_request
        revoked = []

        def revoke_after_count(*args, **kwargs):
            result = prepare(*args, **kwargs)
            if count.called:
                revoked.append(self._revoke_maintenance(authorization))
            return result

        with self.resolver._embedding_bindings.scope():
            self.complete(authorization)
            with (
                patch.object(production, "prepare_provider_plan_request", revoke_after_count),
                patch.object(
                    self.resolver,
                    "_source_item_upper_bound",
                    wraps=self.resolver._source_item_upper_bound,
                ) as count,
                patch.object(
                    self.resolver._embedding_bindings,
                    "describe_ranking",
                    wraps=self.resolver._embedding_bindings.describe_ranking,
                ) as describe,
                patch.object(self.resolver, "_invoke_planner") as invoke,
                self.assertRaisesRegex(
                    RelevanceHostProjectionMaintenanceUnavailable,
                    "^relevance maintenance permission is needed$",
                ),
            ):
                self.complete(authorization)
            count.assert_called_once()
            (result,) = revoked
            self.assertTrue(result.grant_found)
            self.assertFalse(result.already_revoked)
            describe.assert_not_called()
            invoke.assert_not_called()
        self.assertFalse(self.call_log.exists())

    def test_ranking_recounts_changed_corpus_and_forgets_result_on_scope_exit(self):
        self.prepare(text_only_source=True)
        authorization = self.authorize()
        with self.resolver._embedding_bindings.scope():
            self.select_preplan(authorization)
            with patch.object(
                self.resolver, "_invoke_planner", wraps=self.resolver._invoke_planner
            ) as invoke:
                first = self.complete(authorization)
                self.assertEqual(self.complete(authorization), first)
                self.assertEqual(invoke.call_count, 1)
                self.message(self.focus, text="Synthetic second record")
                current = self.planner.prepare_authorization_route(
                    source=authorization.source,
                    records=authorization.activated_records,
                    generation=authorization.generation,
                )
                next_plan = self.complete(current)
                self.assertEqual(self.complete(current), next_plan)
                self.assertEqual(invoke.call_count, 2)
                self.assertEqual(
                    [call.args[1].source_item_upper_bound for call in invoke.call_args_list], [1, 2]
                )
        with patch.object(
            self.resolver, "_invoke_planner", wraps=self.resolver._invoke_planner
        ) as invoke:
            with self.resolver._embedding_bindings.scope():
                self.assertEqual(self.complete(current), next_plan)
                self.assertEqual(self.complete(current), next_plan)
            self.assertEqual(invoke.call_count, 1, "attempt exit retained a pure result")
        self.assertFalse(self.call_log.exists())

    def test_retained_ranking_rejects_changed_native_capabilities(self):
        self.prepare(text_only_source=True)
        authorization = self.authorize()
        self.resolver._native_vector_layouts = object()
        with self.resolver._storage.read() as storage:
            vector_store_type = type(storage.source.session.message_vectors)
        incompatible = NativeVectorIndexCapability(
            index_kind_id="test.hnsw",
            index_kind_digest="sha256:" + "a" * 64,
            algorithm="hnsw",
            representation="float32",
            metric="cosine",
            normalization="unit_l2",
            minimum_dimensions=8,
            maximum_dimensions=16,
        )
        with (
            self.resolver._embedding_bindings.scope(),
            patch.object(vector_store_type, "native_index_capabilities", return_value=()) as caps,
        ):
            self.complete(authorization)
            caps.return_value = (incompatible,)
            with (
                patch.object(self.resolver, "_invoke_planner") as invoke,
                self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
            ):
                self.complete(authorization)
            self.assertEqual(caps.call_count, 2)
            invoke.assert_not_called()
        self.assertFalse(self.call_log.exists())

    def test_retained_ranking_cannot_return_after_runtime_stop(self):
        self.prepare()
        authorization = self.authorize()

        def stop_before_description(scope, *, storage=None):
            self.require_maintenance(scope, storage=storage)
            if storage is None:
                asyncio.run(self.mounted.stop())

        with self.resolver._embedding_bindings.scope():
            self.complete(authorization)
            with (
                patch.object(self.resolver, "_invoke_planner") as invoke,
                self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
            ):
                self.planner.complete_authorization_route(
                    authorization=authorization,
                    require_maintenance_authorization=stop_before_description,
                )
            invoke.assert_not_called()
        self.assertFalse(self.call_log.exists())

    def test_retained_preplan_observes_settings_changed_after_previous_snapshot(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver._embedding_bindings.scope():
            self.revalidate(authorization)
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

    def test_setup_rechecks_indexing_after_the_selected_embedding_connection_review(self):
        from branespace.app.services.extensions.management.update_setup.service import (
            UpdateSetupInspection,
        )
        from branespace.app.services.governance.connections.lifecycle.dtos import (
            ConnectionDefinitionReview,
        )
        from branespace.app.services.models.provider_options.dtos import (
            ModelProviderConnectionReviewNeeded,
        )

        self.prepare()
        review = ConnectionDefinitionReview(
            "conn_fixture",
            "fixture.embedding.account",
            embedding.FIXTURE_PROVIDER_PLUGIN_ID,
            "Embedding account",
        )
        inspection = UpdateSetupInspection(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            storage_provider=self.storage,
            mounted_runtime=self.mounted,
            maintenance_authorization=self.composition.maintenance_authorization_ceremony,
        )
        selected = (MESSAGE_SOURCE_PLUGIN_ID,)
        with patch(
            "branespace.app.services.models.embedding.multimodal_binding.resolve_model_provider_option",
            side_effect=ModelProviderConnectionReviewNeeded(review),
        ):
            blocked = inspection.inspect(updated_plugin_ids=selected)
            (row,) = blocked.items
            self.assertEqual(
                (row.state, row.target.connection_id), ("connection_review", review.connection_id)
            )
            self.assertFalse(blocked.complete)
        (row,) = inspection.inspect(updated_plugin_ids=selected).items
        self.assertEqual(
            (row.state, row.target.source_plugin_id), ("permissions", MESSAGE_SOURCE_PLUGIN_ID)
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
        if self.resolver._native_vector_layouts is None:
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

    def test_source_update_keeps_loaded_release_for_planning_and_indexing(self):
        self.prepare()
        authorization = self.authorize()
        original = self.complete(authorization)
        manifest = self.catalog / "relevance.local_vector" / "plugin.json"
        updated = json.loads(manifest.read_text())
        updated["version"] = "999.0.0"
        updated["settings_schema"] = {}
        manifest.write_text(json.dumps(updated, indent=2) + "\n")

        current = self.complete(authorization)
        self.revalidate(authorization)

        self.assertEqual(
            current.provider_plan.activated_provider, original.provider_plan.activated_provider
        )
        self.assertEqual(
            current.provider_plan.document_embedding_child.binding,
            original.provider_plan.document_embedding_child.binding,
        )
        self.assertFalse(self.call_log.exists(), "source inspection performed an embedding")
        service = self.composition.maintenance_runtime.service
        result = service.reconcile()
        self.assertEqual((result.created, result.unavailable), (1, 0), result)
        for _ in range(6):
            attempt = service.run_once()
            if attempt.state.value == "promoted":
                break
        self.assertEqual(attempt.state.value, "promoted", attempt)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_provider_disable_rejects_retained_planner_manifest(self):
        self.prepare()
        authorization = self.authorize()
        self.complete(authorization)
        disable_plugin(
            home=self.home,
            plugin_id=VECTOR,
            command_origin="local.cli",
            storage_provider=self.storage,
        )

        with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
            self.complete(authorization)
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
        response = self.client.get(API + "/maintenance-authorizations", headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertFalse(self.call_log.exists())


class SQLiteSelectedPlannerTests(SelectedPlannerContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.storage = selected.conversation_storage()

    def test_scoped_http_review_plans_only_its_source_from_a_real_multi_source_catalog(self):
        from tests.integration.relevance.runtime.test_selected_record_retrieval import (
            SQLiteSelectedRecordRetrievalTests,
        )

        fixture = SQLiteSelectedRecordRetrievalTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.prepare()
        asyncio.run(fixture.mounted.stop())
        core = Path(__file__).resolve().parents[4] / "plugins"
        shutil.copytree(core / "core.conversations", fixture.catalog / "core.conversations")
        values = dict(
            home=fixture.home,
            plugin_source_roots=(fixture.catalog,),
            plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=fixture.storage,
        )
        install_plugin(**values)
        enable_plugin(**values)
        result = activate_plugin(**values)
        self.assertTrue(result.activated, result.failure_code)
        loading = load_plugin_runtime_providers(
            home=fixture.home,
            plugin_source_roots=(fixture.catalog,),
            storage_provider=fixture.storage,
        )
        fixture.mounted = mount_plugin_runtime(
            home=fixture.home, source_roots=(fixture.catalog,), loading_result=loading
        )
        fixture.composition = create_production_relevance_composition(
            app_home=fixture.home,
            plugin_source_roots=(fixture.catalog,),
            mounted_runtime=fixture.mounted,
        )
        self.addCleanup(fixture.composition.query_service._settlement_recovery.stop)
        fixture.bind_client()
        planner = fixture.composition.maintenance_authorization_ceremony._planner
        source = fixture.declaration.declaring_plugin_id
        expected_sources = sorted((MESSAGE_SOURCE_PLUGIN_ID, source))
        planned = []
        prepare = planner.prepare_authorization_route

        def track_planning(**arguments):
            planned.append(arguments["source"].source_plugin_id)
            return prepare(**arguments)

        with fixture.storage.session(readonly=True) as session, session.read_snapshot():
            before = tuple(session.events.list_events())
        with patch.object(planner, "prepare_authorization_route", side_effect=track_planning):
            selected = fixture.client.get(
                API + "/maintenance-authorizations",
                headers=AUTHORIZATION,
                params={"source_plugin_id": source},
            )
            self.assertEqual(selected.status_code, 200, selected.text)
            self.assertEqual(
                [row["source_plugin_id"] for row in selected.json()["routes"]], [source]
            )
            self.assertEqual(planned, [source])
            missing = fixture.client.get(
                API + "/maintenance-authorizations",
                headers=AUTHORIZATION,
                params={"source_plugin_id": "example.not_installed"},
            )
            self.assertEqual(missing.status_code, 200, missing.text)
            self.assertEqual(missing.json(), {"routes": []})
            self.assertEqual(planned, [source])
            full = fixture.client.get(API + "/maintenance-authorizations", headers=AUTHORIZATION)
            self.assertEqual(full.status_code, 200, full.text)
            self.assertEqual(
                [row["source_plugin_id"] for row in full.json()["routes"]], expected_sources
            )
            self.assertEqual(planned, [source, *expected_sources])
        with fixture.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(tuple(session.events.list_events()), before)
        self.assertFalse(fixture.call_log.exists(), "permission inspection dispatched embedding")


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
