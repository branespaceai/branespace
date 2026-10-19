"""Explicit real-plugin R&D workflow for compatible embedding release reuse.

Set BRANESPACE_RELEVANCE_PLUGIN_ROOT to a source catalog containing
relevance.local_vector. A clean Core checkout does not require sibling repos.
Only the embedding model is a deterministic fixture; lifecycle, HTTP, authority,
source projection, maintenance and Local Vector storage are production owners.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.server.application.main import create_server_app
from branespace.app.services.agents.conversations.messages.content import PreparedMessageContent
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.relevance.maintenance.worker_protocol import (
    validate_relevance_host_projection_worker_recovery,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_bytes_from_text,
)
from tests.integration.relevance.maintenance.test_service import _unknown_effect_outcome
from tests.support.models import embedding_provider as embedding
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider

VECTOR = "ai.branespace.relevance.local_vector"
MESSAGES = "ai.branespace.core.conversations"
API = "/api/v1/relevance-federations"


class EmbeddingReleaseReuseWorkflowTests(unittest.TestCase):
    def setUp(self):
        plugin_root = os.environ.get("BRANESPACE_RELEVANCE_PLUGIN_ROOT")
        if not plugin_root:
            self.skipTest("requires explicit BRANESPACE_RELEVANCE_PLUGIN_ROOT for real plugin")
        for target in ("socket.getaddrinfo", "socket.socket.connect"):
            self.enterContext(patch(target, side_effect=AssertionError("network prohibited")))
        source = Path(plugin_root) / "relevance.local_vector"
        self.assertTrue((source / "plugin.json").is_file())
        directory = tempfile.TemporaryDirectory(prefix="embedding-release-reuse-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        original = embedding._provider_runtime_source

        def unit_provider(**values):
            return (
                original(**values)
                .replace(
                    'values = (float(index + 1), float(len(block["text"])), purpose_value, 1.0)',
                    "values = (1.0, 0.0, 0.0, 0.0)",
                )
                .replace(
                    'call_log.write("called\\n")',
                    'call_log.write(request.payload["purpose"] + ":" + '
                    'str(len(request.payload["input"])) + "\\n")',
                )
            )

        with (
            patch.object(embedding, "FIXTURE_NORMALIZATION", "unit_l2"),
            patch.object(embedding, "_provider_runtime_source", unit_provider),
        ):
            self.fixture = embedding.build_model_embedding_fixture(self.root)
        self.home, self.catalog = self.fixture.app_home, self.fixture.plugin_source_root
        for name in ("core.conversations", "core.artifacts", "core.relevance"):
            shutil.copytree(CORE_PLUGIN_SOURCE_ROOT / name, self.catalog / name)
        shutil.copytree(
            source,
            self.catalog / "relevance.local_vector",
            ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"),
        )
        for plugin in (VECTOR, MESSAGES):
            install_enable_activate_plugin(self.home, plugin, self.catalog)
        self.settings = replace_plugin_settings(
            storage_provider=sqlite_storage_provider(self.home),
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
        )
        sessions = AgentSessionService(app_home=self.home, plugin_source_roots=(self.catalog,))
        self.focus, self.other = (
            sessions.create_session(
                command_origin="local.cli",
                authority_scope="test.embedding-reuse",
                idempotency_key=key,
            ).session.session_id
            for key in ("focus", "other")
        )
        self.message(self.focus, "Focus topic")
        self.message(self.other, "Related topic")
        self.token = str(uuid4()) + str(uuid4())
        self.client = None
        self.addCleanup(self.close_mount)
        self.mount()
        self.authorize_maintenance()
        self.drive()
        self.assertEqual(self.index()["state"], "ready", self.index())
        self.assertEqual(self.embedding_batches(), (("retrieval_document", 2),))
        self.authorize_query()
        self.assertTrue(self.query()["edges"])

    def event(self, kind, payload):
        with closing(connect_database(database_path(self.home))) as connection:
            SQLiteEventStore(connection).append(
                event_type=kind,
                actor_id="local.node.operator",
                source="kernel.conversation.runtime",
                payload=payload,
            )

    def message(self, conversation, text):
        identity = str(uuid4())
        turn_id = str(uuid4())
        content = PreparedMessageContent(message_content_bytes_from_text(text))
        with (
            sqlite_storage_provider(self.home).session() as session,
            session.transaction() as scope,
        ):
            event = session.events.append(
                event_type="kernel.conversation.turn.accepted",
                actor_id="local.node.operator",
                source="kernel.conversation.runtime",
                payload={
                    "schema_version": 1,
                    "command_origin": "local.cli",
                    "preset_id": "preset_" + uuid4().hex,
                    "preset_revision": "rev_" + uuid4().hex,
                    "execution_profile": AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
                    "agent_provider_id": "fixture.agent",
                    "agent_provider_plugin_id": "ai.branespace.fixture.agent",
                    "model_provider_id": embedding.FIXTURE_PROVIDER_ID,
                    "model_provider_plugin_id": embedding.FIXTURE_PROVIDER_PLUGIN_ID,
                    "model_id": embedding.FIXTURE_MODEL_ID,
                    "conversation_id": conversation,
                    "turn_id": turn_id,
                    "submitted_message_id": identity,
                    "submitted_content_object_id": content.object_id.value,
                },
            )
            session.branes.create_brane(
                brane_id=identity,
                brane_type="core.message",
                source_event_id=event.id,
            )
            session.structured_content.publish(
                brane_id=identity,
                schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                content=content.content,
                scope=scope,
            )
            # Index existing messages without leaving synthetic queued work that
            # would correctly prevent subsequent native schema preparation.
            session.events.append(
                event_type="kernel.conversation.turn.cancelled",
                actor_id="local.node.operator",
                source="kernel.conversation.runtime",
                payload={
                    "schema_version": 1,
                    "conversation_id": conversation,
                    "turn_id": turn_id,
                    "previous_revision": 1,
                    "reason_code": "cancelled_by_user",
                },
            )
        return identity

    def mount(self):
        with patch(
            "branespace.app.server.application.main._generate_http_command_authority_secret",
            return_value=self.token,
        ):
            self.app = create_server_app(app_home=self.home, plugin_source_roots=(self.catalog,))
        self.client = TestClient(self.app, headers={"Authorization": "Bearer " + self.token})
        endpoint = self.app.state.services.relevance_federation_endpoint
        self.maintenance = endpoint._maintenance_runtime
        self.assertTrue(endpoint._query_service._settlement_recovery.reconcile_once())

    def close_mount(self):
        if self.client is not None:
            self.client.close()
            self.client = None
            endpoint = self.app.state.services.relevance_federation_endpoint
            self.maintenance.stop()
            endpoint._query_service._settlement_recovery.stop()
            asyncio.run(self.app.state.plugin_runtime.stop())

    def request(self, method, path, **values):
        response = self.client.request(method, path, **values)
        self.assertLess(response.status_code, 300, response.text)
        return response.json()

    def route(self, source_plugin_id=MESSAGES):
        routes = self.request("GET", API + "/maintenance-authorizations")["routes"]
        return next(item for item in routes if item["source_plugin_id"] == source_plugin_id)

    def index(self, source_plugin_id=MESSAGES):
        return next(
            item
            for item in self.request("GET", API + "/indexes")["indexes"]
            if item["source_plugin_id"] == source_plugin_id
        )

    def authorize_maintenance(self, source_plugin_id=MESSAGES):
        missing = self.route(source_plugin_id).get("embedding_permission")
        if missing:
            self.request(
                "POST",
                API + "/embedding-authorizations/grant",
                json={
                    "source_plugin_id": source_plugin_id,
                    "authority_scope_digest": missing["authority_scope_digest"],
                    "embedding_binding_digest": missing["binding_digest"],
                    "authorize_exact_scope": True,
                },
            )
        route = self.route(source_plugin_id)
        self.assertIn(route["state"], ("permission_needed", "authorized"), route)
        if route["state"] == "permission_needed":
            self.request(
                "POST",
                API + "/maintenance-authorizations/grant",
                json={
                    "source_plugin_id": source_plugin_id,
                    "authority_scope_digest": route["authority_scope_digest"],
                    "authorize_exact_scope": True,
                },
            )

    def authorize_query(self):
        inspection = self.request(
            "GET", API + "/authorizations", params={"focus_session_id": self.focus}
        )
        for route in inspection["routes"]:
            if route["state"] == "permission_needed":
                self.request(
                    "POST",
                    API + "/authorizations/grant",
                    json={
                        "focus_session_id": self.focus,
                        "source_plugin_id": route["source_plugin_id"],
                        "authority_scope_digest": route["authority_scope_digest"],
                        "authorize_exact_scope": True,
                    },
                )

    def query(self):
        return self.request(
            "POST",
            "/api/v1/spatial-semantic-neighborhoods/paged-query",
            json={"focus_session_id": self.focus, "page_size": 24},
        )

    def drive(self):
        self.maintenance.reconcile()
        for _ in range(24):
            result = self.maintenance.run_once()
            self.assertNotIn(str(result.state), ("retry", "outcome_unknown"), result)
            if str(result.state) == "idle":
                return
        self.fail("maintenance did not reach idle within 24 bounded transitions")

    def vectors(self):
        self.assertFalse((self.home / "data" / "plugins").exists())
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            return tuple(
                tuple(row)
                for row in connection.execute(
                    "SELECT job_id,message_id,vector_data FROM relevance_message_vectors "
                    "UNION ALL SELECT v.job_id,r.record_id,v.vector_data "
                    "FROM relevance_record_vectors v JOIN relevance_vector_record_versions r "
                    "ON r.version_id=v.version_id ORDER BY 1,2,3"
                )
            )

    def embedding_batches(self):
        path = self.fixture.provider_call_log_path
        if not path.exists():
            return ()
        return tuple(
            (purpose, int(size))
            for purpose, size in (line.split(":") for line in path.read_text().splitlines())
        )

    def generation_material(self, record):
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            return tuple(
                tuple(row)
                for row in connection.execute(
                    "SELECT r.record_id,r.version_id,f.facet_id,v.facet_digest,"
                    "r.content_object_id,v.vector_data "
                    "FROM relevance_record_vectors v JOIN relevance_vector_record_versions r "
                    "ON r.version_id=v.version_id JOIN relevance_vector_facets f "
                    "ON f.facet_digest=v.facet_digest "
                    "WHERE v.job_id=? ORDER BY r.record_id,f.facet_id",
                    (record.job_id,),
                )
            )

    def upgrade(self, transform=lambda source: source):
        self.close_mount()
        path = self.fixture.provider_manifest_path
        manifest = json.loads(path.read_text())
        manifest["version"] = "0.2.0"
        path.write_text(json.dumps(manifest))
        runtime = path.parent / "runtime.py"
        runtime.write_text(transform(runtime.read_text()) + "\n# compatible provider release\n")
        install_enable_activate_plugin(
            self.home, embedding.FIXTURE_PROVIDER_PLUGIN_ID, self.catalog
        )
        self.mount()

    def test_compatible_release_reuses_promoted_vectors_then_incremental_growth_and_restart(self):
        original = self.index()
        vectors = self.vectors()
        calls = self.fixture.provider_call_count
        self.upgrade()
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.authorize_maintenance()
        self.authorize_query()
        self.assertFalse(self.index()["needs_reindex"], self.index())
        self.drive()
        self.assertEqual(self.index()["state"], "ready", self.index())
        self.assertEqual(self.index()["job_id"], original["job_id"])
        self.assertEqual(self.vectors(), vectors)
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.assertTrue(self.query()["edges"])

        before_growth = self.fixture.provider_call_count
        batches = len(self.embedding_batches())
        self.message(self.other, "One newly added related topic")
        self.drive()
        self.assertEqual(self.fixture.provider_call_count, before_growth + 1)
        self.assertEqual(self.embedding_batches()[batches:], (("retrieval_document", 1),))
        current = self.maintenance.service.read_recovery_record(self.index()["job_id"])
        self.assertIsNotNone(current.authorization.target_generation.base_generation_digest)
        self.assertTrue(set(vectors).issubset(set(self.vectors())))
        self.event("kernel.conversation.session.archived", {"session_id": self.other})
        calls = self.fixture.provider_call_count
        self.drive()
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.assertFalse(self.query()["edges"])
        self.close_mount()
        self.mount()
        self.assertEqual(self.index()["state"], "ready", self.index())
        self.assertEqual(self.fixture.provider_call_count, calls)

    def _assert_semantic_change_requires_reindex(self, transform, *, model_id=None):
        original = self.maintenance.service.read_recovery_record(self.index()["job_id"])
        vectors = self.vectors()
        calls = self.fixture.provider_call_count
        self.upgrade(transform)
        if model_id is not None:
            self.settings = replace_plugin_settings(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                plugin_source_roots=(self.catalog,),
                plugin_id=VECTOR,
                settings={
                    "embedding_target": {
                        "provider_id": embedding.FIXTURE_PROVIDER_ID,
                        "model_id": model_id,
                    }
                },
                expected_revision=self.settings.revision,
                command_origin="local.cli",
            )
        self.authorize_maintenance()
        self.assertTrue(self.index()["needs_reindex"], self.index())
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.assertEqual(self.vectors(), vectors)
        self.authorize_query()
        response = self.client.post(
            "/api/v1/spatial-semantic-neighborhoods/paged-query",
            json={"focus_session_id": self.focus, "page_size": 24},
        )
        self.assertNotEqual(response.status_code, 200, response.text)
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.request(
            "POST",
            API + "/indexes/reindex",
            json={
                "source_plugin_id": MESSAGES,
                "confirmation_digest": self.index()["confirmation_digest"],
                "confirmed": True,
            },
        )
        self.drive()
        self.assertEqual(self.index()["state"], "ready", self.index())
        self.assertEqual(self.fixture.provider_call_count, calls + 1)
        fresh = self.maintenance.service.read_recovery_record(self.index()["job_id"])
        self.assertIsNone(fresh.authorization.target_generation.base_generation_digest)
        historical = self.maintenance.service.read_recovery_record(original.job_id)
        self.assertEqual(historical.authorization, original.authorization)
        self.assertEqual(historical.ranking_descriptor, original.ranking_descriptor)

    def test_document_preprocessing_change_requires_explicit_reindex(self):
        self._assert_semantic_change_requires_reindex(
            lambda source: source.replace(
                embedding.FIXTURE_DOCUMENT_PREPROCESSING_ID, "fixture.document.changed.v2"
            )
        )

    def _upgrade_projection_release(
        self, plugin_id, directory, *, runtime_path=None, transform=lambda source: source
    ):
        self.close_mount()
        folder = self.catalog / directory
        manifest_path = folder / "plugin.json"
        manifest = json.loads(manifest_path.read_text())
        major, minor, release = manifest["version"].split(".")
        manifest["version"] = f"{major}.{minor}.{int(release) + 1}"
        manifest_path.write_text(json.dumps(manifest))
        if runtime_path is not None:
            runtime = folder / runtime_path
            runtime.write_text(transform(runtime.read_text()) + "\n# Projection release.\n")
        install_enable_activate_plugin(self.home, plugin_id, self.catalog)
        self.mount()
        if plugin_id == VECTOR:
            self.assertEqual(
                self.route()["reason_code"], "relevance.maintenance.settings_release_stale"
            )
            self.settings = replace_plugin_settings(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                plugin_source_roots=(self.catalog,),
                plugin_id=VECTOR,
                settings=self.settings.settings,
                expected_revision=self.settings.revision,
                command_origin="local.cli",
            )

    def _upgrade_projection_participant(self, plugin_id, directory, *, runtime_path=None):
        original = self.maintenance.service.read_recovery_record(self.index()["job_id"])
        vectors = self.vectors()
        calls = self.fixture.provider_call_count
        self._upgrade_projection_release(plugin_id, directory, runtime_path=runtime_path)
        self.authorize_maintenance()
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.drive()
        self.assertEqual(self.index()["state"], "ready", self.index())
        self.assertFalse(self.index()["needs_reindex"], self.index())
        self.assertEqual(self.fixture.provider_call_count, calls)
        successor = self.maintenance.service.read_recovery_record(self.index()["job_id"])
        self.assertNotEqual(successor.job_id, original.job_id)
        self.assertIsNotNone(successor.authorization.target_generation.base_generation_digest)
        self.assertEqual(
            successor.ranking_descriptor.vector_space_digest,
            original.ranking_descriptor.vector_space_digest,
        )
        old_material = {(row[1], row[2]) for row in vectors}
        self.assertTrue(old_material.issubset({(row[1], row[2]) for row in self.vectors()}))
        self.authorize_query()
        self.assertTrue(self.query()["edges"])
        self.assertEqual(self.fixture.provider_call_count, calls)
        successor_id = successor.job_id
        self.close_mount()
        self.mount()
        self.assertEqual(self.index()["state"], "ready", self.index())
        self.assertEqual(self.index()["job_id"], successor_id)
        self.assertTrue(self.query()["edges"])
        self.assertEqual(self.fixture.provider_call_count, calls)

    def test_compatible_relevance_owner_release_seeds_and_promotes_without_embedding(self):
        self._upgrade_projection_participant(
            VECTOR, "relevance.local_vector", runtime_path="relevance_local_vector/runtime.py"
        )

    def test_compatible_conversation_source_release_seeds_and_promotes_without_embedding(self):
        self._upgrade_projection_participant(MESSAGES, "core.conversations")

    def test_unchanged_domain_source_settings_save_reuses_vectors_with_fresh_grants(self):
        crm = "ai.branespace.crm.simple"
        source = Path(os.environ["BRANESPACE_RELEVANCE_PLUGIN_ROOT"]) / "crm.simple"
        if not (source / "plugin.json").is_file():
            self.skipTest("requires explicit real crm.simple source beside relevance.local_vector")
        self.close_mount()
        shutil.copytree(
            CORE_PLUGIN_SOURCE_ROOT / "core.domain_records", self.catalog / "core.domain_records"
        )
        shutil.copytree(
            source,
            self.catalog / "crm.simple",
            ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "node_modules"),
        )
        install_enable_activate_plugin(self.home, crm, self.catalog)
        self.mount()
        account = next(
            item
            for item in self.request("GET", "/api/v1/domain-record-types")["record_types"]
            if item["record_type_id"] == "crm.account.v1"
        )
        action = str(uuid4())
        self.request(
            "POST",
            "/api/v1/domain-records/create",
            headers={"Idempotency-Key": action},
            json={
                "declaring_plugin_id": crm,
                "record_type_id": account["record_type_id"],
                "declaration_digest": account["declaration_digest"],
                "action_id": action,
                "document": {"name": "Disposable related account", "lifecycle_stage": "prospect"},
            },
        )
        self.authorize_maintenance(crm)
        self.drive()
        self.assertEqual(self.index(crm)["state"], "ready", self.index(crm))
        original = self.maintenance.service.read_recovery_record(self.index(crm)["job_id"])
        vectors, calls = self.vectors(), self.fixture.provider_call_count
        material = self.generation_material(original)
        self.assertTrue(material)
        document_batches = tuple(
            item for item in self.embedding_batches() if item[0] == "retrieval_document"
        )
        saved = replace_plugin_settings(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=(self.catalog,),
            plugin_id=crm,
            settings={"storage_mode": "local"},
            expected_revision=None,
            command_origin="local.cli",
        )
        self.assertIsNotNone(saved.revision)
        pending = self.route(crm)
        self.assertEqual(pending["state"], "permission_needed", pending)
        self.assertNotEqual(
            pending["authority_scope_digest"],
            original.authorization.payload["maintenance_authority_scope_digest"],
        )
        self.drive()
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.assertEqual(self.vectors(), vectors)
        self.authorize_query()
        query = dict(focus_session_id=self.focus, source_plugin_ids=[crm], max_results=8)
        with closing(connect_database(database_path(self.home))) as connection:
            operations_before = connection.execute(
                "SELECT count(*) FROM relevance_query_operations"
            ).fetchone()[0]
        unavailable = self.request("POST", API + "/query", json=query)
        self.assertEqual(unavailable["state"], "unavailable")
        self.assertEqual(unavailable["results"], [])
        self.assertEqual(
            [
                (route["source_plugin_id"], route["failure_code"])
                for route in unavailable["routes"]["failed"]
            ],
            [(crm, "relevance.ranking_unavailable")],
        )
        with closing(connect_database(database_path(self.home))) as connection:
            self.assertEqual(
                connection.execute("SELECT count(*) FROM relevance_query_operations").fetchone()[0],
                operations_before,
            )
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.assertEqual(self.vectors(), vectors)
        self.authorize_maintenance(crm)
        self.assertFalse(self.index(crm)["needs_reindex"], self.index(crm))
        self.drive()
        self.assertEqual(self.index(crm)["state"], "ready", self.index(crm))
        successor = self.maintenance.service.read_recovery_record(self.index(crm)["job_id"])
        self.assertNotEqual(successor.job_id, original.job_id)
        self.assertEqual(successor.base_generation.job_id, original.job_id)
        self.assertEqual(
            successor.ranking_descriptor.vector_space_digest,
            original.ranking_descriptor.vector_space_digest,
        )
        self.assertEqual(self.generation_material(successor), material)
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.authorize_query()
        self.assertTrue(self.request("POST", API + "/query", json=query)["results"])
        self.close_mount()
        self.mount()
        self.assertEqual(self.index(crm)["state"], "ready", self.index(crm))
        self.assertEqual(self.index(crm)["job_id"], successor.job_id)
        self.assertTrue(self.request("POST", API + "/query", json=query)["results"])
        self.assertEqual(
            tuple(item for item in self.embedding_batches() if item[0] == "retrieval_document"),
            document_batches,
        )

    def test_combined_compatible_releases_retain_vectors_without_embedding(self):
        original = self.maintenance.service.read_recovery_record(self.index()["job_id"])
        vectors, calls = self.vectors(), self.fixture.provider_call_count
        self.upgrade()
        self._upgrade_projection_release(
            VECTOR, "relevance.local_vector", runtime_path="relevance_local_vector/runtime.py"
        )
        self._upgrade_projection_release(MESSAGES, "core.conversations")
        self.authorize_maintenance()
        self.drive()
        self.assertEqual(self.index()["state"], "ready", self.index())
        successor = self.maintenance.service.read_recovery_record(self.index()["job_id"])
        self.assertEqual(successor.base_generation.job_id, original.job_id)
        self.assertEqual(
            successor.ranking_descriptor.vector_space_digest,
            original.ranking_descriptor.vector_space_digest,
        )
        self.assertEqual(self.fixture.provider_call_count, calls)
        old_material = {(row[1], row[2]) for row in vectors}
        self.assertTrue(old_material.issubset({(row[1], row[2]) for row in self.vectors()}))
        self.authorize_query()
        self.assertTrue(self.query()["edges"])
        self.close_mount()
        self.mount()
        self.assertEqual(self.index()["state"], "ready", self.index())
        self.assertTrue(self.query()["edges"])
        self.assertEqual(self.fixture.provider_call_count, calls)

    def test_ranking_recipe_change_requires_explicit_reindex(self):
        original = self.maintenance.service.read_recovery_record(self.index()["job_id"])
        vectors, calls = self.vectors(), self.fixture.provider_call_count

        def change_recipe(source):
            old = 'RERANK_RULE_DIGEST = "sha256:'
            self.assertEqual(source.count(old), 1)
            first, remaining = source.split(old)
            _, remaining = remaining.split('"', 1)
            return first + old + "a" * 64 + '"' + remaining

        self._upgrade_projection_release(
            VECTOR,
            "relevance.local_vector",
            runtime_path="relevance_local_vector/constants.py",
            transform=change_recipe,
        )
        self.authorize_maintenance()
        self.assertTrue(self.index()["needs_reindex"], self.index())
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.assertEqual(self.vectors(), vectors)
        self.request(
            "POST",
            API + "/indexes/reindex",
            json={
                "source_plugin_id": MESSAGES,
                "confirmation_digest": self.index()["confirmation_digest"],
                "confirmed": True,
            },
        )
        self.drive()
        fresh = self.maintenance.service.read_recovery_record(self.index()["job_id"])
        self.assertEqual(self.index()["state"], "ready", self.index())
        self.assertIsNone(fresh.authorization.target_generation.base_generation_digest)
        self.assertNotEqual(fresh.ranking_descriptor.digest, original.ranking_descriptor.digest)
        self.assertEqual(self.fixture.provider_call_count, calls + 1)

    def test_missing_historical_artifact_is_unavailable_and_preserves_promoted_vectors(self):
        original = self.maintenance.service.read_recovery_record(self.index()["job_id"])
        vectors, calls = self.vectors(), self.fixture.provider_call_count
        with closing(connect_database(database_path(self.home))) as connection:
            activation = next(
                event
                for event in SQLiteEventStore(connection).list_events_by_type(
                    event_types=("kernel.plugin.activation.succeeded",)
                )
                if event.payload["plugin_id"] == embedding.FIXTURE_PROVIDER_PLUGIN_ID
            )
        stage = verify_plugin_runtime_artifact_stage(
            app_home=self.home,
            plugin_id=embedding.FIXTURE_PROVIDER_PLUGIN_ID,
            runtime_artifact_revision=activation.payload["runtime_artifact_revision"],
        )
        self.upgrade()
        # Tamper only this disposable home's retained stage, never its live replacement.
        stage.root_path.chmod(0o700)
        stage.root_path.rename(self.root / "missing-historical-stage")
        self.assertEqual(self.route()["state"], "unavailable", self.route())
        index = self.index()
        self.assertFalse(index["needs_reindex"], index)
        response = self.client.post(
            "/api/v1/spatial-semantic-neighborhoods/paged-query",
            json={"focus_session_id": self.focus, "page_size": 24},
        )
        self.assertNotEqual(response.status_code, 200, response.text)
        self.drive()
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.assertEqual(self.vectors(), vectors)
        retained = self.maintenance.service.read_recovery_record(original.job_id)
        self.assertEqual(retained.lifecycle_state.value, "promoted")

    def test_vector_dimension_change_requires_explicit_reindex(self):
        self._assert_semantic_change_requires_reindex(
            lambda source: (
                source.replace('"dimensions": 4', '"dimensions": 8')
                .replace("(1.0, 0.0, 0.0, 0.0)", "(1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)")
                .replace('"<ffff"', '"<ffffffff"')
            )
        )

    def test_requested_model_change_requires_explicit_reindex(self):
        changed_model = "deterministic.embed.v2"
        self._assert_semantic_change_requires_reindex(
            lambda source: source.replace(embedding.FIXTURE_MODEL_ID, changed_model),
            model_id=changed_model,
        )

    def test_compatible_release_does_not_bypass_revoked_maintenance_authority(self):
        self.upgrade()
        self.authorize_maintenance()
        self.authorize_query()
        self.assertFalse(self.index()["needs_reindex"], self.index())
        route = self.route()
        self.request(
            "POST",
            API + "/maintenance-authorizations/revoke",
            json={
                "source_plugin_id": MESSAGES,
                "authority_scope_digest": route["authority_scope_digest"],
                "revoke_exact_scope": True,
            },
        )
        calls = self.fixture.provider_call_count
        vectors = self.vectors()
        self.assertEqual(self.index()["state"], "permission_needed", self.index())
        response = self.client.post(
            "/api/v1/spatial-semantic-neighborhoods/paged-query",
            json={"focus_session_id": self.focus, "page_size": 24},
        )
        self.assertNotEqual(response.status_code, 200, response.text)
        self.drive()
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.assertEqual(self.vectors(), vectors)
        self.authorize_maintenance()
        self.assertTrue(self.query()["edges"])

    def test_provider_upgrade_cannot_restart_an_unknown_partial_generation(self):
        promoted_id = self.index()["job_id"]
        vectors = self.vectors()
        self.message(self.other, "Pending source increment")
        self.maintenance.reconcile()
        self.assertEqual(str(self.maintenance.run_once().state), "seeded")
        calls = self.fixture.provider_call_count
        with patch.object(
            self.maintenance.service._worker_invoker,
            "invoke",
            side_effect=RuntimeError("synthetic transport loss before provider entry"),
        ):
            uncertain = self.maintenance.run_once()
        self.assertEqual(str(uncertain.state), "retry")
        self.upgrade()
        self.authorize_maintenance()

        def unknown(**values):
            record, operation, request = (values["record"], values["operation"], values["request"])
            self.assertEqual(request.payload["phase"], "recover_receipt")
            return validate_relevance_host_projection_worker_recovery(
                _unknown_effect_outcome(record=record, operation=operation, request=request),
                request=request,
                record=record,
                operation=operation,
            )

        # Explicit provider uncertainty is a fault fixture; mere lost Core reply
        # would still be recoverable when a valid private receipt exists.
        with patch.object(self.maintenance.service._worker_invoker, "invoke", side_effect=unknown):
            frozen = self.maintenance.run_once()
        self.assertEqual(str(frozen.state), "outcome_unknown")
        self.assertEqual(frozen.job_id, uncertain.job_id)
        for _ in range(2):
            self.maintenance.reconcile()
            self.assertEqual(str(self.maintenance.run_once().state), "idle")
        response = self.client.post(
            "/api/v1/spatial-semantic-neighborhoods/paged-query",
            json={"focus_session_id": self.focus, "page_size": 24},
        )
        self.assertNotEqual(response.status_code, 200, response.text)
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.assertTrue(set(vectors).issubset(set(self.vectors())))
        promoted = self.maintenance.service.read_recovery_record(promoted_id)
        self.assertEqual(promoted.lifecycle_state.value, "promoted")
