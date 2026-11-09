"""Actual record CRUD, Local Vector maintenance and retrieval on selected Core storage."""

import asyncio
import json
import os
import shutil
import struct
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.services.agents.conversations.messages.storage import registry_for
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
from branespace.kernel.domain.domain_records.projections import DomainRecordCurrentRow
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionGeneration,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    derive_relevance_host_projection_maintenance_route_digest,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalTerm,
    MessageVectorStorageError,
)
from branespace.kernel.ports.relevance.record_vectors import RecordVector, RecordVectorReference
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.domain_records import test_selected_records as records
from tests.integration.relevance.federation.test_http import AUTHORIZATION
from tests.integration.relevance.maintenance._fixtures import NOW, metadata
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
    advance_vector_apply,
    reserve_vector_apply,
)
from tests.integration.relevance.storage.test_message_vectors import (
    MessageVectorContract,
    vector_space,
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
            responses.append(values["response"])
            self.assertTrue(values["response"].claims)
            self.edit_projection(
                "DELETE FROM resource_ownerships WHERE resource_id=?", (created["record_id"],)
            )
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
            intercepted.append(True)
            self.edit_projection(
                "DELETE FROM resource_ownerships WHERE resource_id=?", (created["record_id"],)
            )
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
class MySQLSelectedRecordRetrievalTests(SelectedRecordRetrievalContract, SelectedMySQLRecordFixture):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerSelectedRecordRetrievalTests(
    SelectedRecordRetrievalContract, SelectedSQLServerRecordFixture
):
    pass


class RecordVectorContract:
    _native_statement = MessageVectorContract._native_statement
    artifact = MessageVectorContract.artifact
    retire_fixture_job = MessageVectorContract.retire_fixture_job

    def vectors_fixture(self, *, dimensions=3, long_identities=False, open_apply=True):
        space = vector_space(dimensions)
        suffix = ".long_" + "a" * 5000 if long_identities else ""
        plugin = "test.records.a" + uuid4().hex + suffix
        original = metadata(1, source_plugin_id=plugin, provider_id="test.vector.a" + uuid4().hex)
        descriptor = replace(
            original.ranking_descriptor, vector_space_digest=space.digest, dimensions=dimensions
        )
        facets = RelevanceHostProjectionFacetSet.from_declarations(
            source_plugin_id=plugin,
            declarations=tuple(
                RelevanceHostProjectionFacetDeclaration(
                    "record." + name + suffix,
                    "sha256:" + sha256((plugin + name).encode()).hexdigest(),
                )
                for name in ("title", "note")
            ),
        )
        payload = dict(original.payload)
        route = derive_relevance_host_projection_maintenance_route_digest(
            **{
                key: (facets if key == "facet_set" else payload[key])
                for key in (
                    "operation_route_digest",
                    "source_authority_id",
                    "source_corpus_id",
                    "privacy_scope_digest",
                    "tenant_scope_digest",
                    "source_plugin_id",
                    "facet_set",
                    "provider_id",
                    "provider_plugin_id",
                    "provider_runtime_artifact_digest",
                    "maintenance_authority_scope_digest",
                )
            }
        )
        target = RelevanceHostProjectionGeneration(
            1, route, descriptor.projection_space_digest, None
        )
        payload.update(
            maintenance_route_digest=route,
            facet_set=facets.payload,
            ranking_descriptor=descriptor.payload,
            target_generation=target.payload,
        )
        selected = RelevanceHostProjectionJobMetadata.from_payload(payload)
        with self.provider.session() as session, session.transaction() as scope:
            registry = registry_for(session)
            vectors, source_rows = [], []
            for number in range(2):
                stable = registry.create_brane_in_current_transaction(
                    scope=scope, brane_type="test.record", actor_id=None
                )
                version = registry.create_brane_in_current_transaction(
                    scope=scope, brane_type="test.record.version", actor_id=None
                )
                content = session.structured_content.publish(
                    brane_id=version.id,
                    schema_id="test.record.v1",
                    content=json.dumps({"title": f"Synthetic {number}"}).encode(),
                    scope=scope,
                )
                event = session.events.append(
                    event_type="test.record.created",
                    source="test.record.fixture",
                    actor_id=None,
                    payload={"record_id": stable.id, "version_id": version.id},
                )
                row = session.domain_records.create(
                    DomainRecordCurrentRow(
                        declaring_plugin_id=plugin,
                        record_type_id="test.record.v1",
                        record_id=stable.id,
                        declaration_digest="sha256:" + "9" * 64,
                        stable_brane_type="test.record",
                        version_brane_type="test.record.version",
                        revision=1,
                        current_version_brane_id=version.id,
                        content_object_id=content.object_id.value,
                        lifecycle_state="active",
                        label="Synthetic",
                        summary="",
                        semantic_text="" if number == 0 else "Synthetic",
                        created_event_id=event.id,
                        created_event_sequence=event.sequence,
                        created_event_at=event.created_at,
                        changed_event_id=event.id,
                        changed_event_sequence=event.sequence,
                        changed_event_at=event.created_at,
                    )
                )
                self.assertEqual(row.summary, "")
                self.assertEqual(row.semantic_text, "" if number == 0 else "Synthetic")
                source_rows.append(row)
                for facet in facets.declarations:
                    source = RecordVectorReference(
                        stable.id,
                        version.id,
                        content.object_id,
                        facet.facet_id,
                        facet.facet_declaration_digest,
                    )
                    raw = struct.pack("<" + str(dimensions) + "f", 1.0, *([0.0] * (dimensions - 1)))
                    vectors.append(
                        RecordVector(
                            source,
                            raw,
                            (MessageLexicalTerm("u:" + format(number, "024x"), number + 1),),
                        )
                    )
            job = session.runtime.create_job(
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload
            )
            parent = session.relevance_projections.create(
                scope=scope,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id, metadata=selected
                ),
                target_corpus_revision=2,
                now=NOW,
            )
            if open_apply:
                reserve_vector_apply(session, parent, 2, NOW)
        self.addCleanup(self.retire_fixture_job, job.id)
        return job.id, space, tuple(sorted(vectors, key=lambda v: v.source.key)), source_rows

    def publish_records(self, job, space, vectors):
        with self.provider.session() as session, session.transaction() as scope:
            session.record_vectors.publish(
                job_id=job, vector_space=space, vectors=vectors, scope=scope
            )

    def read_records(self, job, **values):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.record_vectors.read_page(job_id=job, **values)

    def test_record_facets_preserve_bytes_pagination_and_current_versions(self):
        job, space, vectors, rows = self.vectors_fixture()
        self.publish_records(job, space, vectors)
        self.publish_records(job, space, vectors)
        self.assertEqual(self.read_records(job), vectors)
        first = self.read_records(job, limit=1)
        self.assertEqual(first, vectors[:1])
        self.assertEqual(self.read_records(job, after=first[0].source.key), vectors[1:])
        with self.assertRaises(TransactionScopeError), self.provider.session(readonly=True) as session:
            session.record_vectors.count(job_id=job)
        # A rejected read may retire its participant; valid reads use a new owner.
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_vectors.count(job_id=job), 4)
        row = rows[0]
        with self.provider.session() as session, session.transaction():
            event = session.events.append(
                event_type="test.record.tombstoned",
                source="test.record.fixture",
                actor_id=None,
                payload={"record_id": row.record_id},
            )
            session.domain_records.tombstone(
                declaring_plugin_id=row.declaring_plugin_id,
                record_type_id=row.record_type_id,
                record_id=row.record_id,
                declaration_digest=row.declaration_digest,
                expected_revision=1,
                changed_event_id=event.id,
                changed_event_sequence=event.sequence,
                changed_event_at=event.created_at,
            )
        self.assertEqual(
            self.read_records(job), tuple(v for v in vectors if v.source.record_id != row.record_id)
        )
        with self.assertRaises(MessageVectorStorageError):
            self.publish_records(job, space, vectors)
        second_job, second_space, second_vectors, _ = self.vectors_fixture(dimensions=5)
        self.publish_records(second_job, second_space, second_vectors)
        self.assertEqual(self.read_records(second_job), second_vectors)

    def test_long_source_and_facet_identities_are_not_truncated(self):
        job, space, vectors, _ = self.vectors_fixture(long_identities=True)
        self.assertGreater(len(vectors[0].source.facet_id), 4000)
        self.publish_records(job, space, vectors)
        self.assertEqual(self.read_records(job), vectors)

    def test_wrong_record_content_facet_space_and_conflict_publish_nothing(self):
        job, space, vectors, _ = self.vectors_fixture()
        for source in (
            replace(vectors[1].source, record_id=str(uuid4())),
            replace(vectors[1].source, version_id=str(uuid4())),
            replace(vectors[1].source, content_object_id=ObjectId("0" * 64)),
            replace(vectors[1].source, facet_id="other"),
            replace(vectors[1].source, facet_declaration_digest="sha256:" + "0" * 64),
        ):
            with self.provider.session() as session, session.transaction() as scope:
                with self.assertRaises(MessageVectorStorageError):
                    session.record_vectors.publish(
                        job_id=job,
                        vector_space=space,
                        vectors=(vectors[0], replace(vectors[1], source=source)),
                        scope=scope,
                    )
                self.assertEqual(session.record_vectors.count(job_id=job), 0)
                with self.assertRaises(MessageVectorStorageError):
                    session.record_vectors.read_page(job_id=job)
        with self.assertRaises(MessageVectorStorageError):
            self.publish_records(job, vector_space(5), vectors)
        self.publish_records(job, space, vectors[:1])
        for bad in (
            replace(vectors[0], lexical_terms=()),
            replace(vectors[0], vector_f32le=struct.pack("<3f", 0, 1, 0)),
        ):
            with self.provider.session() as session, session.transaction() as scope:
                with self.assertRaises(MessageVectorStorageError):
                    session.record_vectors.publish(
                        job_id=job, vector_space=space, vectors=(bad, vectors[1]), scope=scope
                    )
                self.assertEqual(session.record_vectors.read_page(job_id=job), vectors[:1])

    def replace_record_version(self, row):
        with self.provider.session() as session, session.transaction() as scope:
            registry = registry_for(session)
            version = registry.create_brane_in_current_transaction(
                scope=scope, brane_type="test.record.version", actor_id=None
            )
            body = session.structured_content.publish(
                brane_id=version.id,
                schema_id="test.record.v1",
                content=b'{"title":"Replacement"}',
                scope=scope,
            )
            event = session.events.append(
                event_type="test.record.replaced",
                source="test.record.fixture",
                actor_id=None,
                payload={"record_id": row.record_id, "version_id": version.id},
            )
            session.domain_records.replace(
                declaring_plugin_id=row.declaring_plugin_id,
                record_type_id=row.record_type_id,
                record_id=row.record_id,
                declaration_digest=row.declaration_digest,
                expected_revision=1,
                current_version_brane_id=version.id,
                content_object_id=body.object_id.value,
                label="Replacement",
                summary="",
                semantic_text="",
                changed_event_id=event.id,
                changed_event_sequence=event.sequence,
                changed_event_at=event.created_at,
            )
        return version, body

    def test_native_record_vector_constraints_and_source_cascade(self):
        job, space, vectors, rows = self.vectors_fixture()
        self.publish_records(job, space, vectors[:1])
        source = vectors[0].source
        artifact = self.artifact(job, space, vectors[0])
        foreign = list(artifact.metadata)
        foreign[0], foreign[5] = "sha256:" + "f" * 64, "sha256:" + "0" * 64
        tests = (
            (
                "INSERT INTO relevance_vector_record_versions(version_id,record_id,content_object_id) "
                "VALUES (?,?,?)",
                (str(uuid4()), source.record_id, source.content_object_id.value),
            ),
            (
                "INSERT INTO relevance_vector_artifacts(artifact_digest,scope_digest,source_kind,"
                "source_id,version_id,facet_digest,content_object_id,space_digest,material_evidence_digest) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                tuple(foreign),
            ),
            (
                "INSERT INTO relevance_artifact_terms(artifact_digest,token,term_count) VALUES (?,?,?)",
                (artifact.artifact_digest, "u:" + "f" * 24, 0),
            ),
            (
                "UPDATE relevance_vector_artifacts SET version_id=? WHERE artifact_digest=?",
                (str(uuid4()), artifact.artifact_digest),
            ),
        )
        for statement, values in tests:
            with (
                self.provider.session() as session,
                session.transaction(),
                self.assertRaises(self.native_error),
                session.message_vectors._atomic(),
            ):
                self._native_statement(session, statement, values)
        # A current record still owns its body. Replace it canonically before
        # releasing the old version; otherwise the current-record FK must deny it.
        self.replace_record_version(next(row for row in rows if row.record_id == source.record_id))
        with self.provider.session() as session, session.transaction() as scope:
            # The source owner releases its body reference; vectors and lexical
            # terms must disappear with it without a provider-specific cleanup.
            self.assertEqual(len(session.record_vectors._existing_vectors(job, vectors[:1])), 1)
            session.structured_content.remove_references(brane_id=source.version_id, scope=scope)
            retained = session.record_vectors._existing_vectors(job, vectors[:1])
            self.assertEqual(len(retained), 1)
            self.assertIsNone(retained[0]["vector_data"])
            self.assertEqual(len(session.record_vectors._term_rows(job, (source.key,))), 0)
            self.assertEqual(session.record_vectors.count(job_id=job), 0)
        self.assertEqual(self.read_records(job), ())

    def test_record_batch_fault_rolls_back_shared_descriptors_and_all_rows(self):
        job, space, vectors, _ = self.vectors_fixture()
        with self.provider.session() as session, session.transaction() as scope:
            store = session.message_vectors
            with (
                patch.object(
                    store._artifacts,
                    "stage",
                    side_effect=RuntimeError("Synthetic private stage failure"),
                ),
                self.assertRaises(RuntimeError),
            ):
                session.record_vectors.publish(
                    job_id=job, vector_space=space, vectors=vectors, scope=scope
                )
            self.assertEqual(session.record_vectors.count(job_id=job), 0)
            with self.assertRaises(MessageVectorStorageError):
                session.record_vectors.read_page(job_id=job)
        self.publish_records(job, space, vectors)
        self.assertEqual(self.read_records(job), vectors)

    def test_replacement_and_another_plugin_cannot_reuse_old_vectors(self):
        job, space, vectors, rows = self.vectors_fixture()
        other_job, _, other_vectors, _ = self.vectors_fixture()
        foreign = replace(
            other_vectors[0].source,
            facet_id=vectors[0].source.facet_id,
            facet_declaration_digest=vectors[0].source.facet_declaration_digest,
        )
        with self.assertRaises(MessageVectorStorageError):
            self.publish_records(job, space, (replace(vectors[0], source=foreign),))
        self.publish_records(job, space, vectors)
        with self.provider.session() as session, session.transaction():
            advance_vector_apply(session, job, NOW)
        row = rows[0]
        version, body = self.replace_record_version(row)
        retained = tuple(item for item in vectors if item.source.record_id != row.record_id)
        self.assertEqual(self.read_records(job), retained)
        with self.assertRaises(MessageVectorStorageError):
            self.publish_records(job, space, vectors)
        changed = tuple(
            replace(
                item,
                source=replace(
                    item.source, version_id=version.id, content_object_id=body.object_id
                ),
            )
            for item in vectors
            if item.source.record_id == row.record_id
        )
        self.publish_records(job, space, changed)
        self.assertEqual(
            self.read_records(job),
            tuple(sorted((*retained, *changed), key=lambda item: item.source.key)),
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_vectors.count(job_id=other_job), 0)

    def test_native_record_dimensions_fail_without_weakening_other_references(self):
        job, space, vectors, _ = self.vectors_fixture()
        self.publish_records(job, space, vectors[:1])
        artifact = self.artifact(job, space, vectors[0])
        with self.provider.session() as session, session.transaction():
            with self.assertRaises(self.native_error), session.message_vectors._atomic():
                self._native_statement(
                    session,
                    "DELETE FROM relevance_vector_payloads WHERE artifact_digest=?",
                    (artifact.artifact_digest,),
                )
                self._native_statement(
                    session,
                    "INSERT INTO relevance_vector_payloads(artifact_digest,version_id,content_object_id,vector_data) "
                    "VALUES (?,?,?,?)",
                    (
                        artifact.artifact_digest,
                        artifact.version_id,
                        artifact.content_object_id,
                        struct.pack("<2f", 1, 0),
                    ),
                )
            self.assertEqual(session.record_vectors.read_page(job_id=job), vectors[:1])

    def test_foreign_record_participant_and_invalid_page_are_rejected(self):
        job, space, vectors, _ = self.vectors_fixture()
        self.publish_records(job, space, vectors)
        for options in (
            {"limit": 0},
            {"limit": 33},
            {"limit": True},
            {"after": ["bad"]},
            {"after": (str(uuid4()), "bad")},
        ):
            with self.assertRaises(MessageVectorStorageError):
                self.read_records(job, **options)
        with self.provider.session() as first, self.provider.session(readonly=True) as second:
            first.record_vectors = second.record_vectors
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("Foreign record-vector participant entered selected snapshot")
        with (
            self.provider.session() as first,
            self.provider.session(readonly=True) as second,
            first.transaction() as scope,
            self.assertRaises(TransactionScopeError),
        ):
            second.record_vectors.publish(
                job_id=job, vector_space=space, vectors=vectors, scope=scope
            )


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
