"""Actual record CRUD, Local Vector maintenance and retrieval on selected Core storage."""

import asyncio
import json
import os
import shutil
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.services.extensions.domain_records import authority
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.settings.commands import replace_plugin_settings
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.mount import mount_plugin_runtime
from branespace.app.services.relevance.maintenance import worker_protocol
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionMaintenanceService,
)
from branespace.app.services.relevance.runtime.production import (
    create_production_relevance_composition,
)
from tests.integration.domain_records import test_selected_records as records
from tests.integration.relevance.federation.test_http import AUTHORIZATION
from tests.integration.relevance.native_vectors.record_contract import RecordVectorContract
from tests.integration.relevance.runtime import test_selected_planner as planner
from tests.integration.relevance.runtime import test_selected_retrieval as retrieval
from tests.integration.relevance.runtime import test_selected_worker as worker
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SelectedMySQLRecordFixture,
    SelectedOracleRecordFixture,
    SelectedPostgreSQLRecordFixture,
    SelectedSQLServerRecordFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)
from tests.support.models import embedding_provider as embedding
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class SelectedRecordRetrievalContract:
    arrange = records.SelectedRecordContract.arrange
    prepare_record_schema = records.SelectedRecordContract.prepare_record_schema
    create = records.SelectedRecordContract.create
    foreign_record = records.SelectedRecordContract.foreign_record
    edit_projection = records.SelectedRecordContract.edit_projection
    message = planner.SelectedPlannerContract.message
    finish = worker.SelectedWorkerContract.finish
    bind_client = retrieval.SelectedRetrievalContract.bind_client
    authorize_query = retrieval.SelectedRetrievalContract.authorize_query
    query = retrieval.SelectedRetrievalContract.query
    query_facts = retrieval.SelectedRetrievalContract.query_facts
    route = planner.SelectedPlannerContract.route

    def send(self, operation, **values):
        action = values.get("action_id")
        return self.record_client.post(
            "/api/v1/domain-records/" + operation,
            headers=AUTHORIZATION | ({"Idempotency-Key": action} if action else {}),
            json=self.record_identity | values,
        )

    def prepare(self, *, extra_facets=()):
        plugin_root = os.environ.get("BRANESPACE_RELEVANCE_PLUGIN_ROOT")
        if not plugin_root:
            self.skipTest("requires explicit real relevance.local_vector source")
        write_plugin = records.fixture._write_plugin

        def record_plugin(root):
            write_plugin(root)
            path = root / "catalog_item" / "plugin.json"
            manifest = json.loads(path.read_text())
            manifest["semantic_facets"] = [
                {
                    "facet_id": "example.catalog_item.title",
                    "stable_brane_type": "example.catalog_item",
                    "version_brane_type": "example.catalog_item.version",
                    "has_version_relation_type": "example.catalog_item.has_version",
                    "presentable_source_relation_type": "example.catalog_item.has_version",
                    "material_selector": "/title",
                    "representation_recipe_id": "semantic.text.field_utf8_nfkc.v1",
                    "material_kind": "text",
                }
            ]
            manifest["semantic_facets"].extend(extra_facets)
            manifest["relevance_routes"] = [
                {"authority_mode_id": "local", "kind": "host_local_projection"}
            ]
            path.write_text(json.dumps(manifest))

        with patch.object(records.fixture, "_write_plugin", side_effect=record_plugin):
            records.SelectedRecordContract.prepare(self)
        self.record_client = self.client
        self.message(self.focus, text="Synthetic private record retrieval focus")
        self.catalog = self.root
        embedding._copy_contract_steward(self.catalog)
        self.call_log = self.home / "embedding-calls.log"
        provider_source = embedding._provider_runtime_source

        def unit_provider(**values):
            return provider_source(**values).replace(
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
        shutil.copytree(core / "core.relevance", self.catalog / "core.relevance")
        shutil.copytree(
            Path(plugin_root) / "relevance.local_vector",
            self.catalog / "relevance.local_vector",
            ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "node_modules"),
        )
        for plugin_id in (embedding.FIXTURE_PROVIDER_PLUGIN_ID, planner.VECTOR):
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
        replace_plugin_settings(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            plugin_id=planner.VECTOR,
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
        asyncio.run(self.mounted.stop())
        loading = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.catalog,), storage_provider=self.storage
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.catalog,), loading_result=loading
        )
        self.composition = create_production_relevance_composition(
            app_home=self.home, plugin_source_roots=(self.catalog,), mounted_runtime=self.mounted
        )
        self.addCleanup(self.composition.query_service._settlement_recovery.stop)
        # CRUD and relevance share the same newly mounted runtime generation.
        self.endpoint = records.AppDomainRecordEndpoint(
            app_home=self.home, plugin_source_roots=(self.catalog,), mounted_runtime=self.mounted
        )
        self.record_client = self.enterContext(TestClient(records._route_app(self.endpoint)))
        self.planner = self.composition.maintenance_authorization_ceremony._planner
        self.bind_client()

    def authorize(self):
        route = self.route()
        self.assertIn("embedding_permission", route, route)
        missing = route["embedding_permission"]
        response = self.client.post(
            planner.API + "/embedding-authorizations/grant",
            headers=AUTHORIZATION,
            json={
                "source_plugin_id": records.fixture.PLUGIN_ID,
                "authority_scope_digest": missing["authority_scope_digest"],
                "embedding_binding_digest": missing["binding_digest"],
                "authorize_exact_scope": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        route = self.route()
        self.assertEqual(route["state"], "permission_needed", route)
        response = self.client.post(
            planner.API + "/maintenance-authorizations/grant",
            headers=AUTHORIZATION,
            json={
                "source_plugin_id": records.fixture.PLUGIN_ID,
                "authority_scope_digest": route["authority_scope_digest"],
                "authorize_exact_scope": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        (source,), activated = self.planner.source_catalogs()
        return self.planner.prepare_authorization_route(
            source=source, records=activated[source.source_plugin_id], generation=None
        )

    def test_record_batch_source_change_after_capture_prevents_dispatch(self):
        from tests.integration.relevance.maintenance.test_warm_batch_observation import (
            require_record_batch_release_proof,
        )

        require_record_batch_release_proof(self)

    def test_real_record_index_and_query_use_selected_private_storage(self):
        self.prepare()
        created, _ = self.create("Selected private record for retrieval")
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        result = service.reconcile()
        self.assertEqual((result.created, result.unavailable), (1, 0), result)
        with patch.object(
            authority,
            "select_core_storage",
            side_effect=AssertionError("retained provider required"),
        ):
            self.finish(service, authorization)
        self.authorize_query()
        result = self.query()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["results"], result.text)
        self.assertIn(created["record_id"], result.text)
        self.assertEqual(self.query_facts()[-1].payload["record"]["state"], "succeeded")

    def test_record_lookup_shares_live_embedding_grants_and_honors_revocation(self):
        from branespace.app.services.models.embedding import bound_storage, invocation_events
        from branespace.app.services.relevance.query.response_validation import (
            RelevanceQueryValidation,
        )

        self.prepare()
        created, _ = self.create("Private record matching the conversation")
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        self.finish(service, authorization)
        self.authorize_query()

        query_sessions, shared_grants = set(), []
        query_grant = RelevanceQueryValidation.grant
        model_grant = bound_storage._exact_grant_state

        def check_query(owner, request, route, storage):
            query_sessions.add(getattr(storage, "source", storage).session)
            return query_grant(owner, request, route, storage)

        def check_model(**kwargs):
            if kwargs.get("_session") in query_sessions:
                shared_grants.append(kwargs["_session"])
            return model_grant(**kwargs)

        with (
            patch.object(RelevanceQueryValidation, "grant", check_query),
            patch.object(bound_storage, "_exact_grant_state", check_model),
        ):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(created["record_id"], response.text)
        self.assertTrue(
            shared_grants, "The model grant opened a separate read from the query grant"
        )

        before = self.call_log.read_text()
        record_started = invocation_events.record_model_embedding_started_event

        def revoke_after_start(**kwargs):
            result = record_started(**kwargs)
            worker.SelectedWorkerContract.revoke(self, authorization)
            return result

        with patch.object(
            invocation_events, "record_model_embedding_started_event", revoke_after_start
        ):
            refused = self.query()
        self.assertEqual(refused.status_code, 503, refused.text)
        self.assertNotIn(created["record_id"], refused.text)
        self.assertEqual(self.call_log.read_text(), before)

    def test_multiple_record_facets_keep_distinct_vectors_and_a_valid_record_claim(self):
        self.prepare(
            extra_facets=(
                {
                    "facet_id": "example.catalog_item.note",
                    "stable_brane_type": "example.catalog_item",
                    "version_brane_type": "example.catalog_item.version",
                    "has_version_relation_type": "example.catalog_item.has_version",
                    "presentable_source_relation_type": "example.catalog_item.has_version",
                    "material_selector": "/note",
                    "representation_recipe_id": "semantic.text.field_utf8_nfkc.v1",
                    "material_kind": "text",
                },
            )
        )
        created, _ = self.create()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        self.finish(service, authorization)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            parent = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            vectors = session.record_vectors.read_page(job_id=parent.job_id)
            self.assertEqual(len(vectors), 2)
            self.assertEqual({row.source.record_id for row in vectors}, {created["record_id"]})
            self.assertEqual(
                {row.source.facet_id for row in vectors},
                {"example.catalog_item.title", "example.catalog_item.note"},
            )
        self.authorize_query()
        response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(created["record_id"], response.text)
        (result,) = response.json()["results"]
        self.assertIn(result["facet"]["facet_id"], {row.source.facet_id for row in vectors})
        self.assertEqual(
            result["source_lineage"][0]["relation_type_id"], "example.catalog_item.has_version"
        )

    def test_replacement_then_tombstone_update_the_real_index(self):
        self.prepare()
        created, _ = self.create("Old material must not be embedded")
        updated = self.send(
            "replace",
            action_id=str(uuid4()),
            record_id=created["record_id"],
            expected_revision=1,
            document={"title": "Current selected private material", "note": "Synthetic"},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        invoke = worker_protocol._invoke_presealed_model_embedding
        disclosed = []

        def capture(**values):
            disclosed.append(values.get("material_inputs") or values["text_inputs"])
            return invoke(**values)

        with patch.object(worker_protocol, "_invoke_presealed_model_embedding", capture):
            self.finish(service, authorization)
        self.assertIn("Current selected private material", str(disclosed))
        self.assertNotIn("Old material", str(disclosed))
        self.authorize_query()
        self.assertIn(created["record_id"], self.query().text)
        calls_before_tombstone = len(self.call_log.read_text().splitlines())
        removed = self.send(
            "tombstone", action_id=str(uuid4()), record_id=created["record_id"], expected_revision=2
        )
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(service.reconcile().created, 1)
        self.finish(service, authorization, calls=calls_before_tombstone)
        result = self.query()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["results"], [])

    def test_foreign_record_blocks_personal_feed_before_materialization(self):
        self.prepare()
        created, _ = self.create()
        foreign = self.foreign_record(created["record_id"])
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        with patch.object(
            records.queries,
            "_read_exact_document",
            side_effect=AssertionError("no unauthorized materialization"),
        ) as read:
            attempt = service.run_once()
        self.assertNotEqual(str(attempt.state), "promoted", attempt)
        read.assert_not_called()
        self.assertFalse(self.call_log.exists())
        with service._read_storage() as storage:
            self.assertIsNone(
                storage.projections.get_promoted_for_route(
                    authorization.source_coordinate.maintenance_route_digest(
                        authorization.sealed_route
                    )
                )
            )
        self.assertNotIn(foreign.content_object_id, repr(attempt))

    def test_forged_owner_projection_cannot_authorize_indexing(self):
        self.prepare()
        created, _ = self.create()
        foreign = self.foreign_record(created["record_id"])
        self.edit_projection(
            "UPDATE resource_ownerships SET principal_id=?,private_space_id=? WHERE resource_id=?",
            (self.principal.principal_id, self.principal.private_space_id, foreign.record_id),
        )
        self.authorize()
        result = self.composition.maintenance_runtime.service.reconcile()
        self.assertEqual((result.created, result.unavailable), (0, 1), result)
        self.assertFalse(self.call_log.exists())

    def test_retained_record_reader_rejects_different_history_before_embedding(self):
        self.prepare()
        self.create()
        self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        reader = service._record_storage
        history_id = str(uuid4())
        reader.history = replace(
            reader.history,
            history_id=history_id,
            identity=replace(reader.history.identity, history_id=history_id),
        )
        attempt = service.run_once()
        self.assertNotEqual(str(attempt.state), "promoted", attempt)
        self.assertFalse(self.call_log.exists())

    def displace_record_owner(self, record_id):
        # Native fields reference this row. Keep the record intact and change its scope.
        other = ConversationStorageContract.provision_scope(SimpleNamespace(provider=self.storage))
        self.edit_projection(
            "UPDATE resource_ownerships SET principal_id=?, private_space_id=? WHERE resource_id=?",
            (other.principal_id, other.private_space_id, record_id),
        )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.ownership.get_owned(record_id, self.principal))

    def test_ownership_loss_after_provider_response_withholds_record_claims(self):
        self.prepare()
        created, _ = self.create()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        self.finish(service, authorization)
        self.authorize_query()
        owner = self.composition.query_service
        current = owner._response_is_current
        responses = []

        def remove_before_release(*args, **values):
            self.assertTrue(values["response"].claims)
            self.displace_record_owner(created["record_id"])
            responses.append(values["response"])
            return current(*args, **values)

        with patch.object(owner, "_response_is_current", remove_before_release):
            result = self.query()
        self.assertTrue(responses)
        self.assertEqual(result.status_code, 503, result.text)
        self.assertNotIn(created["record_id"], result.text)
        self.assertNotEqual(self.query_facts()[-1].payload["record"]["state"], "succeeded")

    def test_ownership_loss_at_embedding_entry_prevents_model_dispatch(self):
        self.prepare()
        created, _ = self.create()
        self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        invoke = worker_protocol._invoke_presealed_model_embedding
        intercepted = []

        def remove_owner_before_embedding(**values):
            self.displace_record_owner(created["record_id"])
            intercepted.append(True)
            return invoke(**values)

        with patch.object(
            worker_protocol, "_invoke_presealed_model_embedding", remove_owner_before_embedding
        ):
            for _ in range(8):
                service.run_once()
                if intercepted:
                    break
        self.assertEqual(intercepted, [True])
        self.assertFalse(
            self.call_log.exists(), "private material reached the model after loss of ownership"
        )

    def test_lost_record_worker_reply_recovers_receipt_without_reembedding(self):
        self.prepare()
        created, _ = self.create()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        invoke = service._invoke_worker

        def lose_reply(**values):
            invoke(**values)
            raise RuntimeError("Synthetic completed worker acknowledgement loss")

        with patch.object(service, "_invoke_worker", lose_reply):
            result = service.run_once()
        self.assertEqual(result.reason_code, "relevance.maintenance.provider_outcome_unresolved")
        restarted = RelevanceHostProjectionMaintenanceService(
            app_home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
            resolve_embedding_preplan=service._planner._resolve_embedding_preplan,
            complete_provider_plan=service._planner._complete_provider_plan,
        )
        with patch.object(
            restarted, "_build_batch", side_effect=AssertionError("receipt lookup only")
        ):
            self.assertEqual(str(restarted.run_once().state), "recovered")
        self.finish(restarted, authorization)
        self.authorize_query()
        result = self.query()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn(created["record_id"], result.text)


class SQLiteSelectedRecordRetrievalTests(SelectedRecordRetrievalContract, unittest.TestCase):
    setUp = retrieval.SQLiteSelectedRetrievalTests.setUp
    prepare_record_schema = records.SQLiteSelectedRecordTests.prepare_record_schema


class PostgreSQLSelectedRecordRetrievalTests(
    SelectedRecordRetrievalContract, SelectedPostgreSQLRecordFixture
):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleSelectedRecordRetrievalTests(
    SelectedRecordRetrievalContract, SelectedOracleRecordFixture
):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLSelectedRecordRetrievalTests(
    SelectedRecordRetrievalContract, SelectedMySQLRecordFixture
):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerSelectedRecordRetrievalTests(
    SelectedRecordRetrievalContract, SelectedSQLServerRecordFixture
):
    pass


class SQLiteRecordVectorTests(RecordVectorContract, SQLiteVectorFixture, unittest.TestCase):
    engine = "sqlite"


class PostgreSQLRecordVectorTests(RecordVectorContract, PostgreSQLVectorFixture):
    engine = "postgresql"


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleRecordVectorTests(RecordVectorContract, OracleVectorFixture, unittest.TestCase):
    engine = "oracle"

    def test_empty_record_clobs_round_trip_without_accepting_nulls(self):
        from branespace.data_layer.oracle.database.statements import row as native_row
        from branespace.data_layer.oracle.extensions.domain_records import (
            _RECORD_COLUMNS,
            _row_from_oracle,
        )

        _, _, _, records = self.vectors_fixture()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            stored = native_row(
                session._connection,
                f"SELECT {_RECORD_COLUMNS} FROM plugin_domain_record_current WHERE record_id=:1",
                (records[0].record_id,),
            )
            self.assertEqual(stored["summary_chars"], 0)
            self.assertEqual(stored["semantic_text_chars"], 0)
            self.assertEqual(_row_from_oracle(stored), records[0])
            expected = tuple(
                sorted(records, key=lambda item: (-item.changed_event_sequence, item.record_id))
            )
            self.assertEqual(
                session.domain_records.list_page(
                    declaring_plugin_id=records[0].declaring_plugin_id,
                    record_type_id=records[0].record_type_id,
                    declaration_digest=records[0].declaration_digest,
                    limit=5,
                ),
                expected,
            )
            self.assertEqual(
                session.domain_records.list_semantic_snapshot_for_plugin(
                    declaring_plugin_id=records[0].declaring_plugin_id,
                    declaration_identities=(
                        (records[0].record_type_id, records[0].declaration_digest),
                    ),
                    limit=5,
                ),
                expected,
            )
            for field in ("summary", "semantic_text"):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    _row_from_oracle(stored | {field: None, field + "_chars": None})


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLRecordVectorTests(RecordVectorContract, MySQLVectorFixture, unittest.TestCase):
    engine = "mysql"


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerRecordVectorTests(RecordVectorContract, SQLServerVectorFixture, unittest.TestCase):
    engine = "sqlserver"
