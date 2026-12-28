"""Authenticated artifact import and contextual Engine/model execution on both engines.

This disposable R&D proof does not admit PostgreSQL as a startup provider.
"""

import json
import os
import time
import unittest
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_runs.composition import AppAgentRunCommand
from branespace.app.server.features.agents.agent_sessions import (
    AgentSessionWorker,
    AppAgentSessionEndpoint,
)
from branespace.app.server.features.artifacts.composition import AppArtifactImportEndpoint
from branespace.app.services.agents.composition_presets import create_agent_run_composition_preset
from branespace.app.services.agents.runs.core import grant_agent_run_model_authority
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE as PROFILE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.runs.invocation import test_external_conversation_history as plugins
from tests.integration.agents.sessions.http_session_fixtures import PATH, route_services
from tests.integration.substrate.artifacts.test_http_artifact_import import (
    ARTIFACT_IMPORT_CONTENT_TYPE,
    _envelope,
)
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture

AUTHORITY = "test:personal-native-worker"
TOKEN = "synthetic-personal-worker-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


class ContextualWorkerContract:
    activate = runtime_fixture.RuntimeStorageContract.activate

    def prepare(self):
        # Native Core stores metadata; personal text remains in the local object home.
        ensure_home(self.home)
        engine_root = Path(
            os.environ.get("BRANESPACE_TEST_ENGINE_ROOT", plugins.EXTERNAL_PLUGIN_SOURCE_ROOT)
        )
        self.assertTrue((engine_root / "agentic_engine" / "plugin.json").is_file())
        sources = self.home / "fixture-sources"
        self.call_log = self.home / "model-calls.jsonl"
        plugins._write_capturing_model_provider(sources, call_log=self.call_log)
        source = sources / "external_history_model" / "external_history_model_runtime.py"
        source.write_text(
            source.read_text()
            .replace("provider_class='cloud_api'", "provider_class='deterministic_test'")
            .replace("data_egress_class='external_provider'", "data_egress_class='none'")
        )
        self.roots = (plugins.CORE_PLUGIN_SOURCE_ROOT, sources, engine_root)
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        for plugin_id in (
            plugins.MODEL_PLUGIN_ID,
            "ai.branespace.context.compaction",
            plugins.EXTERNAL_AGENT_PLUGIN_ID,
        ):
            result = self.activate(plugin_id, self.roots)
            self.assertTrue(result.activated, result)
        self.preset = create_agent_run_composition_preset(
            home=self.home,
            storage_provider=self.provider,
            display_name="Native worker proof",
            agent_provider_id=plugins.EXTERNAL_AGENT_PROVIDER_ID,
            agent_provider_plugin_id=plugins.EXTERNAL_AGENT_PLUGIN_ID,
            model_provider_id=plugins.MODEL_PROVIDER_ID,
            model_provider_plugin_id=plugins.MODEL_PLUGIN_ID,
            model_id=plugins.MODEL_ID,
            command_origin="local.cli",
            actor_id="local.node.operator",
        ).preset
        runtime = self.load_runtime(self.provider)
        granted = grant_agent_run_model_authority(
            home=self.home,
            storage_provider=self.provider,
            runtime_snapshot=runtime,
            plugin_source_roots=self.roots,
            command_origin="local.http",
            actor_id="local.node.operator",
            agent_provider_id=plugins.EXTERNAL_AGENT_PROVIDER_ID,
            expected_agent_provider_plugin_id=plugins.EXTERNAL_AGENT_PLUGIN_ID,
            model_provider_id=plugins.MODEL_PROVIDER_ID,
            expected_model_provider_plugin_id=plugins.MODEL_PLUGIN_ID,
            model_id=plugins.MODEL_ID,
            execution_profile=PROFILE,
        )
        self.assertTrue(granted.conjunction_active, granted)
        self.assertEqual(
            {item.kind for item in granted.required_grants}, {"leaf_model", "conversation_history"}
        )

    def load_runtime(self, provider):
        return load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=self.roots, storage_provider=provider
        )

    def client(self, provider, *, start_worker=True):
        service = AgentSessionService(
            app_home=self.home, plugin_source_roots=self.roots, storage_provider=provider
        )
        command = AppAgentRunCommand(
            app_home=self.home,
            plugin_source_roots=self.roots,
            runtime_loading_result=self.load_runtime(provider),
            storage_provider=provider,
        )
        worker = AgentSessionWorker(
            service=service,
            command=command,
            authority_scope=AUTHORITY,
            generation_id=new_worker_generation_id(),
            poll_seconds=0.01,
        )
        endpoint = AppAgentSessionEndpoint(service=service, worker=worker)
        services = replace(
            route_services(
                endpoint,
                verifier=LocalHttpCommandAuthorityVerifier(
                    expected_token=TOKEN, authority_scope=AUTHORITY
                ),
            ),
            lifespan_startup_service=worker if start_worker else None,
            artifact_import_endpoint=AppArtifactImportEndpoint(
                app_home=self.home, plugin_source_roots=self.roots, storage_provider=provider
            ),
        )
        return TestClient(create_asgi_app(services=services))

    def submit(self, client, session_id, *, key, text):
        response = client.post(
            f"{PATH}/{session_id}/turns",
            headers={**HEADERS, "Idempotency-Key": key},
            json={
                "preset_id": self.preset.preset_id,
                "preset_revision": self.preset.revision,
                "goal": [{"type": "text", "text": text}],
            },
        )
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["turn"]["turn_id"]

    def wait_for_completed(self, client, session_id, turn_id):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            response = client.get(f"{PATH}/{session_id}", headers=HEADERS)
            self.assertEqual(response.status_code, 200, response.text)
            turn = next(item for item in response.json()["turns"] if item["turn_id"] == turn_id)
            if turn["state"] == "completed":
                self.assertEqual(turn["output_text_blocks"], ["captured history"])
                return turn
            self.assertIn(turn["state"], {"queued", "running"}, turn)
            time.sleep(0.02)
        self.fail(f"worker did not complete turn: {turn}")

    def import_attachment(self, client, *, key="import", content=b"selected artifact bytes"):
        reply = client.post(
            "/api/v1/artifact-imports",
            content=_envelope("proof.txt", "text/plain", content),
            headers={
                **HEADERS,
                "Idempotency-Key": key,
                "Content-Type": ARTIFACT_IMPORT_CONTENT_TYPE,
            },
        )
        self.assertEqual(reply.status_code, 201, reply.text)
        artifact = reply.json()["artifact"]
        return {
            "position": 1,
            "artifact_id": artifact["artifact_id"],
            "artifact_version_id": artifact["version_id"],
            "content_object_id": artifact["content_object_id"],
            "display_name": artifact["display_name"],
            "media_type": artifact["media_type"],
            "size_bytes": artifact["content_size_bytes"],
        }

    def submit_attachment(self, client, session_id, attachment, *, key="attached", confirmed=True):
        return client.post(
            f"{PATH}/{session_id}/turns",
            headers={**HEADERS, "Idempotency-Key": key},
            json={
                "preset_id": self.preset.preset_id,
                "preset_revision": self.preset.revision,
                "goal": [{"type": "text", "text": "Read this exact file"}],
                "attachments": [attachment],
                "attachment_egress_confirmed": confirmed,
            },
        )

    def test_import_never_bootstraps_missing_personal_identity(self):
        from branespace.app.services.artifacts import ArtifactImportError, import_artifact

        if not hasattr(self, "destination"):
            from uuid import uuid4

            from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
                SQLiteConversationStorageProvider,
            )
            from branespace.data_layer.sqlite.runtime.initialization import (
                SQLiteCoreStorageBootstrap,
            )
            from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

            self.home = self.home / "unbound-store"
            self.home.mkdir()
            identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
            SQLiteCoreStorageBootstrap(database_path(self.home)).initialize(identity)
            self.provider = SQLiteConversationStorageProvider(database_path(self.home))

        with self.assertRaises(ArtifactImportError):
            import_artifact(
                home=self.home,
                storage_provider=self.provider,
                plugin_source_roots=(plugins.CORE_PLUGIN_SOURCE_ROOT,),
                content=b"private",
                display_name="file.txt",
                media_type="text/plain",
                command_origin="local.cli",
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.local_identity.read())
            self.assertFalse(
                any(
                    event.event_type == "kernel.brane.created"
                    and event.payload.get("brane_type") == "core.artifact"
                    for event in session.events.list_events()
                )
            )
        self.assertFalse((self.home / "objects" / "sha256").exists())

    def test_http_import_contextual_worker_restart_download_delete(self):
        self.prepare()
        with self.client(self.provider) as client:
            attachment = self.import_attachment(client)
            duplicate = client.post(
                "/api/v1/artifact-imports",
                content=_envelope("proof.txt", "text/plain", b"selected artifact bytes"),
                headers={
                    **HEADERS,
                    "Idempotency-Key": "import",
                    "Content-Type": ARTIFACT_IMPORT_CONTENT_TYPE,
                },
            )
            self.assertEqual(duplicate.json()["artifact_id"], attachment["artifact_id"])
            created = client.post(PATH, headers={**HEADERS, "Idempotency-Key": "create"}, json={})
            self.assertEqual(created.status_code, 201, created.text)
            session_id = created.json()["session"]["session_id"]
            refused = self.submit_attachment(client, session_id, attachment, confirmed=False)
            self.assertEqual(refused.status_code, 422, refused.text)
            submitted = self.submit_attachment(client, session_id, attachment)
            self.assertEqual(submitted.status_code, 202, submitted.text)
            turn_id = submitted.json()["turn"]["turn_id"]
            turn = self.wait_for_completed(client, session_id, turn_id)
            self.assertTrue(turn["attachments"][0]["is_first_appearance"])
        with self.client(self.reopen()) as client:
            duplicate = self.submit_attachment(client, session_id, attachment)
            self.assertEqual(duplicate.status_code, 202, duplicate.text)
            self.assertEqual(duplicate.json()["turn"]["turn_id"], turn_id)
            download = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}/artifacts/{attachment['artifact_version_id']}/content",
                headers=HEADERS,
            )
            self.assertEqual(download.status_code, 200, download.text)
            self.assertEqual(download.content, b"selected artifact bytes")
            archived = client.delete(
                f"{PATH}/{session_id}", headers={**HEADERS, "Idempotency-Key": "archive"}
            )
            self.assertEqual(archived.status_code, 200, archived.text)
            deleted = client.post(
                f"{PATH}/{session_id}/delete-permanently",
                headers={**HEADERS, "Idempotency-Key": "delete"},
            )
            self.assertEqual(deleted.status_code, 200, deleted.text)
            self.assertEqual(client.get(f"{PATH}/{session_id}", headers=HEADERS).status_code, 404)
        # The independent artifact/version reference retains its local CAS bytes.
        self.assertEqual(
            LocalObjectStore(root=self.home / "objects").get(
                ObjectId(attachment["content_object_id"])
            ),
            b"selected artifact bytes",
        )
        calls = [json.loads(line) for line in self.call_log.read_text().splitlines()]
        self.assertEqual(len(calls), 1)
        blocks = [block for block in calls[0]["input"] if block["type"] == "artifact"]
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["content_object_id"], attachment["content_object_id"])
        if hasattr(self, "destination"):
            self.assertFalse(database_path(self.home).exists())

    def test_foreign_unowned_and_cross_parent_inputs_fail_before_content(self):
        from unittest.mock import patch

        from branespace.app.services.artifacts.publication import (
            record_artifact_graph_in_current_transaction,
        )
        from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
        from branespace.kernel.services.branes.service import BraneRegistryService

        self.prepare()
        foreign_scope = native.ConversationStorageContract.provision_scope(self)
        with self.client(self.provider, start_worker=False) as client:
            own = self.import_attachment(client)
            other = self.import_attachment(client, key="second", content=b"second object")
            created = client.post(PATH, headers={**HEADERS, "Idempotency-Key": "create"}, json={})
            session_id = created.json()["session"]["session_id"]
            candidates = [
                {
                    **own,
                    "artifact_version_id": other["artifact_version_id"],
                    "content_object_id": other["content_object_id"],
                    "size_bytes": other["size_bytes"],
                }
            ]
            for owned in (True, False):
                with self.provider.session() as session, session.transaction() as scope:
                    registry = BraneRegistryService(
                        branes=session.branes,
                        relations=session.relations,
                        events=session.events,
                        transactions=session.transactions,
                    )
                    stored = LocalObjectStore(root=self.home / "objects").put(
                        b"foreign private artifact"
                    )
                    graph = record_artifact_graph_in_current_transaction(
                        registry=registry,
                        scope=scope,
                        stored_object=stored,
                        actor_id=foreign_scope.principal_id,
                    )
                    if owned:
                        record_resource_ownership(
                            registry=registry,
                            ownership=session.ownership,
                            transaction_scope=scope,
                            principal_scope=foreign_scope,
                            resource_id=graph.artifact.id,
                            actor_id=foreign_scope.principal_id,
                        )
                candidates.append(
                    {
                        **own,
                        "artifact_id": graph.artifact.id,
                        "artifact_version_id": graph.version.id,
                        "content_object_id": stored.object_id.value,
                        "size_bytes": stored.size_bytes,
                    }
                )
            for index, candidate in enumerate(candidates):
                with (
                    self.subTest(index=index),
                    patch.object(
                        LocalObjectStore,
                        "inspect_metadata",
                        side_effect=AssertionError("unauthorized object access"),
                    ) as read,
                ):
                    reply = self.submit_attachment(
                        client, session_id, candidate, key=f"bad-{index}"
                    )
                    self.assertEqual(reply.status_code, 422, reply.text)
                    read.assert_not_called()
            self.assertEqual(
                client.get(f"{PATH}/{session_id}", headers=HEADERS).json()["turns"], []
            )
        self.assertFalse(self.call_log.exists())

    def test_revoked_model_grant_prevents_queued_contextual_egress(self):
        from branespace.app.services.agents.runs.core import revoke_agent_run_model_authority

        self.prepare()
        with self.client(self.provider, start_worker=False) as client:
            attachment = self.import_attachment(client)
            created = client.post(PATH, headers={**HEADERS, "Idempotency-Key": "create"}, json={})
            session_id = created.json()["session"]["session_id"]
            submitted = self.submit_attachment(client, session_id, attachment)
            self.assertEqual(submitted.status_code, 202, submitted.text)
            turn_id = submitted.json()["turn"]["turn_id"]
        revoked = revoke_agent_run_model_authority(
            home=self.home,
            storage_provider=self.provider,
            runtime_snapshot=self.load_runtime(self.provider),
            plugin_source_roots=self.roots,
            command_origin="local.http",
            actor_id="local.node.operator",
            agent_provider_id=plugins.EXTERNAL_AGENT_PROVIDER_ID,
            expected_agent_provider_plugin_id=plugins.EXTERNAL_AGENT_PLUGIN_ID,
            model_provider_id=plugins.MODEL_PROVIDER_ID,
            expected_model_provider_plugin_id=plugins.MODEL_PLUGIN_ID,
            model_id=plugins.MODEL_ID,
            execution_profile=PROFILE,
        )
        self.assertFalse(revoked.conjunction_active)
        from unittest.mock import patch

        original_get = LocalObjectStore.get
        attachment_reads = []

        def observe_get(store, object_id):
            if object_id.value == attachment["content_object_id"]:
                attachment_reads.append(object_id.value)
            return original_get(store, object_id)

        with (
            patch.object(LocalObjectStore, "get", observe_get),
            self.client(self.reopen()) as client,
        ):
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                reply = client.get(f"{PATH}/{session_id}", headers=HEADERS)
                self.assertEqual(reply.status_code, 200, reply.text)
                turn = next(item for item in reply.json()["turns"] if item["turn_id"] == turn_id)
                if turn["state"] in {"failed", "cancelled"}:
                    break
                time.sleep(0.02)
            else:
                self.fail("revoked queued turn did not settle")
        self.assertEqual(attachment_reads, [])
        self.assertFalse(self.call_log.exists())

    def test_missing_or_wrong_retained_authority_denies_before_object_materialization(self):
        from unittest.mock import patch

        from branespace.app.services.agents.sessions import AgentSessionUnavailable

        self.prepare()
        with self.client(self.provider, start_worker=False) as client:
            attachment = self.import_attachment(client)
            created = client.post(PATH, headers={**HEADERS, "Idempotency-Key": "create"}, json={})
            submitted = self.submit_attachment(
                client, created.json()["session"]["session_id"], attachment
            )
            self.assertEqual(submitted.status_code, 202, submitted.text)
        service = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=self.roots,
            storage_provider=self.provider,
        )
        generation = new_worker_generation_id()
        claimed = service.claim_next_turn(generation_id=generation)
        self.assertIsNotNone(claimed)
        command = AppAgentRunCommand(
            app_home=self.home,
            plugin_source_roots=self.roots,
            runtime_loading_result=self.load_runtime(self.provider),
            storage_provider=self.provider,
        )
        with patch.object(
            LocalObjectStore, "get", side_effect=AssertionError("premature object read")
        ) as read:
            with self.assertRaises(AgentSessionUnavailable):
                service.read_submitted_request_blocks(claimed=claimed, generation_id=generation)
            wrong = replace(
                claimed,
                selection=replace(claimed.selection, model_provider_plugin_id="foreign.model"),
            )
            with self.assertRaises(AgentSessionUnavailable):
                command.contextual_materialization_authority(claimed=wrong)
            command._app_home = self.home / "another-home"
            with self.assertRaises(AgentSessionUnavailable):
                command.contextual_materialization_authority(claimed=claimed)
            read.assert_not_called()
        self.assertFalse(self.call_log.exists())

    def test_committed_import_lost_ack_is_not_repeated(self):
        from contextlib import contextmanager

        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        self.prepare()
        original = self.provider

        class LostGraphReply:
            @contextmanager
            def session(self, *, readonly=False):
                with original.session(readonly=readonly) as session:
                    transaction = session.transaction

                    @contextmanager
                    def graph_transaction():
                        before = len(
                            [
                                event
                                for event in session.events.list_events()
                                if event.event_type == "kernel.brane.created"
                                and event.payload.get("brane_type") == "core.artifact"
                            ]
                        )
                        with transaction() as scope:
                            yield scope
                        after = len(
                            [
                                event
                                for event in session.events.list_events()
                                if event.event_type == "kernel.brane.created"
                                and event.payload.get("brane_type") == "core.artifact"
                            ]
                        )
                        if after > before:
                            raise TransactionCommitOutcomeUnknownError(
                                "synthetic lost acknowledgement"
                            )

                    session.transaction = graph_transaction
                    yield session

        from tests.integration.substrate.artifacts import test_http_artifact_import as http_fixture

        client = http_fixture.HttpArtifactImportTests()._client(
            AppArtifactImportEndpoint(
                app_home=self.home,
                plugin_source_roots=self.roots,
                storage_provider=LostGraphReply(),
            )
        )
        kwargs = dict(
            content=_envelope("proof.txt", "text/plain", b"exact imported object"),
            headers=http_fixture._headers("uncertain"),
        )
        reply = client.post("/api/v1/artifact-imports", **kwargs)
        self.assertEqual(reply.status_code, 503, reply.text)
        retry = client.post("/api/v1/artifact-imports", **kwargs)
        self.assertEqual(retry.json()["result_state"], "duplicate_in_progress")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                sum(
                    event.event_type == "kernel.brane.created"
                    and event.payload.get("brane_type") == "core.artifact"
                    for event in session.events.list_events()
                ),
                1,
            )

    def test_completed_import_receipt_requires_current_private_graph_and_exact_content(self):
        from contextlib import contextmanager

        from branespace.app.services.artifacts.commands import ARTIFACT_IMPORT_COMMAND
        from branespace.app.services.artifacts.publication import (
            record_artifact_graph_in_current_transaction,
        )
        from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
        from branespace.kernel.services.branes.service import BraneRegistryService
        from tests.integration.substrate.artifacts import test_http_artifact_import as http_fixture

        self.prepare()
        endpoint = AppArtifactImportEndpoint(
            app_home=self.home, plugin_source_roots=self.roots, storage_provider=self.provider
        )
        client = http_fixture.HttpArtifactImportTests()._client(endpoint)
        body = _envelope("proof.txt", "text/plain", b"first object")
        for key, data in (("first", b"first object"), ("second", b"different object")):
            reply = client.post(
                "/api/v1/artifact-imports",
                content=_envelope("proof.txt", "text/plain", data),
                headers=http_fixture._headers(key),
            )
            self.assertEqual(reply.status_code, 201, reply.text)
        scope = CommandIdempotencyScope(
            command_name=ARTIFACT_IMPORT_COMMAND,
            command_origin="local.http",
            authority_scope="test-scope",
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            other = session.idempotency.get(scope=scope, idempotency_key="second")
        original = self.provider

        class SubstitutedReceipt:
            def __init__(self, artifact_id):
                self.artifact_id = artifact_id

            @contextmanager
            def session(self, *, readonly=False):
                with original.session(readonly=readonly) as session:
                    store = session.idempotency
                    reserve, get = store.reserve, store.get

                    def substituted(record):
                        return (
                            replace(record, invocation_id=self.artifact_id)
                            if record is not None and record.idempotency_key == "first"
                            else record
                        )

                    def changed_reservation(**kwargs):
                        result = reserve(**kwargs)
                        return replace(result, record=substituted(result.record))

                    store.reserve = changed_reservation
                    store.get = lambda **kwargs: substituted(get(**kwargs))
                    yield session

        def require_denied(artifact_id):
            bad = http_fixture.HttpArtifactImportTests()._client(
                AppArtifactImportEndpoint(
                    app_home=self.home,
                    plugin_source_roots=self.roots,
                    storage_provider=SubstitutedReceipt(artifact_id),
                )
            )
            reply = bad.post(
                "/api/v1/artifact-imports", content=body, headers=http_fixture._headers("first")
            )
            self.assertEqual(reply.status_code, 503, reply.text)
            self.assertNotIn(artifact_id, reply.text)

        # The operational receipt does not create authority for another content graph.
        require_denied(other.invocation_id)
        foreign_scope = native.ConversationStorageContract.provision_scope(self)
        with self.provider.session() as session, session.transaction() as transaction:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            stored = LocalObjectStore(root=self.home / "objects").put(b"first object")
            graph = record_artifact_graph_in_current_transaction(
                registry=registry,
                scope=transaction,
                stored_object=stored,
                actor_id="local.node.operator",
            )
            record_resource_ownership(
                registry=registry,
                ownership=session.ownership,
                transaction_scope=transaction,
                principal_scope=foreign_scope,
                resource_id=graph.artifact.id,
                actor_id="local.node.operator",
            )
        require_denied(graph.artifact.id)
        valid = client.post(
            "/api/v1/artifact-imports", content=body, headers=http_fixture._headers("first")
        )
        self.assertEqual(valid.json()["result_state"], "duplicate_completed")


class SQLiteContextualWorkerTests(ContextualWorkerContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = runtime_fixture.SQLiteRuntimeStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLContextualWorkerTests(ContextualWorkerContract, unittest.TestCase):
    setUp = runtime_fixture.PostgreSQLRuntimeStorageTests.setUp
    reopen = runtime_fixture.PostgreSQLRuntimeStorageTests.reopen
