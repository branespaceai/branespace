"""Canonical HTTP presentation after real record indexing on selected Core storage."""

import json
import os
import socket
import subprocess
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import uvicorn
from fastapi.testclient import TestClient

from branespace.app.server.features.extensions.domain_record_authorities.composition import (
    AppDomainRecordAuthorityEndpoint,
)
from branespace.app.services.extensions.domain_records import authority, queries
from branespace.app.services.extensions.management.settings.commands import (
    _settings_schema_activation_resolver,
)
from branespace.kernel.domain.extensions.plugin_settings import validate_plugin_settings_document
from branespace.kernel.services.extensions.plugin_settings import PluginSettingsService
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.domain_records import test_domain_record_commands as fixture
from tests.integration.relevance.federation.test_http import AUTHORIZATION
from tests.integration.relevance.runtime import test_selected_record_retrieval as records
from tests.integration.relevance.storage.fixture import SelectedPostgreSQLRecordFixture
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)

AUTHORITY_API = "/api/v1/domain-record-authorities"


class SelectedRecordPresentationContract:
    arrange = records.SelectedRecordRetrievalContract.arrange
    prepare_record_schema = records.SelectedRecordRetrievalContract.prepare_record_schema
    create = records.SelectedRecordRetrievalContract.create
    send = records.SelectedRecordRetrievalContract.send
    prepare = records.SelectedRecordRetrievalContract.prepare
    route = records.SelectedRecordRetrievalContract.route
    authorize = records.SelectedRecordRetrievalContract.authorize
    authorize_query = records.SelectedRecordRetrievalContract.authorize_query
    query = records.SelectedRecordRetrievalContract.query
    query_facts = records.SelectedRecordRetrievalContract.query_facts
    finish = records.SelectedRecordRetrievalContract.finish
    bind_client = records.SelectedRecordRetrievalContract.bind_client
    edit_projection = records.SelectedRecordRetrievalContract.edit_projection

    def message(self, *args, **values):
        result = records.SelectedRecordRetrievalContract.message(self, *args, **values)
        self.presentation_anchor = result[0]
        return result

    def bind_presentation(self):
        self.authority_endpoint = AppDomainRecordAuthorityEndpoint(
            storage_provider=self.storage,
            app_home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
        )
        services = replace(
            self.client.app.state.services,
            domain_record_endpoint=self.endpoint,
            domain_record_authority_endpoint=self.authority_endpoint,
        )
        self.client = self.enterContext(TestClient(create_asgi_app(services=services)))
        self.record_client = self.client

    def test_current_authority_is_inspected_in_the_selected_database(self):
        self.prepare()
        created, _ = self.create("Private selected presentation")
        self.bind_presentation()
        listed = self.client.get(AUTHORITY_API, headers=AUTHORIZATION)
        self.assertEqual(listed.status_code, 200, listed.text)
        # Implicit Core-local authority is inspected by identity; it is not a
        # selectable dataset and does not appear in the selection inventory.
        self.assertEqual(listed.json(), {"authorities": []})
        inspected = self.client.get(
            AUTHORITY_API + "/" + self.record_identity["declaring_plugin_id"],
            headers=AUTHORIZATION,
        )
        self.assertEqual(inspected.status_code, 200, inspected.text)
        self.assertEqual(inspected.headers["cache-control"], "no-store")
        authority = inspected.json()
        self.assertEqual(authority["selected_mode_id"], "local")
        self.assertIsNotNone(authority["authority_scope_digest"])
        read = self.send(
            "read",
            record_id=created["record_id"],
            expected_authority={
                "mode_id": authority["selected_mode_id"],
                "settings_revision": authority["settings_revision"],
                "scope_digest": authority["authority_scope_digest"],
            },
        )
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.json()["document"]["title"], "Private selected presentation")

    def run_presenter(self, created, *, expected="ready", after_query=None):
        application = self.client.app

        async def app(scope, receive, send):
            async def intervene(message):
                if (
                    after_query is not None
                    and scope.get("path") == "/api/v1/relevance-federations/query"
                    and message["type"] == "http.response.body"
                    and not message.get("more_body", False)
                ):
                    after_query()
                await send(message)

            await application(scope, receive, intervene)

        shell = Path(__file__).resolve().parents[4] / "shell" / "web"
        executable = shell / "node_modules" / ".bin" / "vitest"
        self.assertTrue(executable.is_file(), "Shell development dependencies are required")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            server = uvicorn.Server(
                uvicorn.Config(app, lifespan="off", access_log=False, log_level="error")
            )
            thread = threading.Thread(
                target=server.run, kwargs={"sockets": [listener]}, daemon=True
            )
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while not server.started and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(server.started, "disposable HTTP server failed to start")
                output = self.home / "presentation-output.json"
                fixture = self.home / "presentation-fixture.json"
                fixture.write_text(
                    json.dumps(
                        {
                            "apiBase": f"http://127.0.0.1:{listener.getsockname()[1]}",
                            "focusSessionId": self.focus,
                            "anchor": self.presentation_anchor,
                            "recordId": created["record_id"],
                            "label": "Private selected presentation",
                            "expected": expected,
                            "output": str(output),
                        }
                    )
                )
                completed = subprocess.run(
                    [
                        str(executable),
                        "run",
                        "--environment",
                        "node",
                        "src/bridge/relevance/relevanceRecordStorage.integration.test.ts",
                    ],
                    cwd=shell,
                    env=os.environ | {"BRANESPACE_TEST_RECORD_PRESENTATION": str(fixture)},
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                return json.loads(output.read_text())
            finally:
                server.should_exit = True
                thread.join(timeout=5)
                self.assertFalse(thread.is_alive(), "disposable HTTP server did not stop")

    def prepare_indexed_presentation(self):
        self.prepare()
        created, _ = self.create("Private selected presentation")
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        self.finish(service, authorization)
        self.authorize_query()
        self.bind_presentation()
        return created

    def test_real_shell_presenter_reads_selected_private_records(self):
        created = self.prepare_indexed_presentation()
        with patch.object(authority, "select_core_storage", side_effect=AssertionError("retain")):
            result = self.run_presenter(created)
        self.assertEqual(len(self.query_facts()), 4)
        self.assertEqual(result["result"]["records"][0]["recordId"], created["record_id"])

    def test_ownership_loss_after_ranking_prevents_canonical_body_disclosure(self):
        created = self.prepare_indexed_presentation()
        other_owner = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        reads = []

        def remove_ownership():
            # Native record fields reference this row. Change its scope while
            # keeping the record and its fields available to the storage reader.
            self.edit_projection(
                "UPDATE resource_ownerships SET principal_id=?, private_space_id=? "
                "WHERE resource_id=?",
                (other_owner.principal_id, other_owner.private_space_id, created["record_id"]),
            )
            read = queries._read_exact_document

            def forbidden(*args, **values):
                reads.append(True)
                return read(*args, **values)

            self.enterContext(patch.object(queries, "_read_exact_document", forbidden))

        result = self.run_presenter(created, expected="withheld", after_query=remove_ownership)
        self.assertEqual(reads, [])
        self.assertEqual(result["result"]["records"], [])

    def test_retained_authority_reader_rejects_wrong_history(self):
        self.prepare()
        self.bind_presentation()
        path = AUTHORITY_API + "/" + self.record_identity["declaring_plugin_id"]
        self.assertEqual(self.client.get(path, headers=AUTHORIZATION).status_code, 200)
        storage = self.authority_endpoint._ceremony._record_storage
        history_id = str(uuid4())
        wrong = replace(
            storage.history,
            history_id=history_id,
            identity=replace(storage.history.identity, history_id=history_id),
        )
        with patch.object(storage, "history", wrong):
            response = self.client.get(path, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("authority_scope_digest", response.text)

    def test_declared_local_authority_reads_the_selected_settings_snapshot(self):
        write_plugin = fixture._write_plugin

        def declared_authority(root):
            write_plugin(root)
            path = root / "catalog_item" / "plugin.json"
            manifest = json.loads(path.read_text())
            manifest["domain_record_authority"] = {
                "selector_setting": "/storage_mode",
                "default_mode": "local",
                "modes": [{"id": "local", "kind": "core_local"}],
            }
            manifest["settings_schema"] = {
                "type": "object",
                "properties": {"storage_mode": {"type": "string", "enum": ["local"]}},
                "required": ["storage_mode"],
                "additionalProperties": False,
            }
            path.write_text(json.dumps(manifest))

        with patch.object(fixture, "_write_plugin", declared_authority):
            self.prepare()
        # Seed canonical settings through their owner. This test inspects an
        # existing selection; it does not qualify runtime authority switching.
        with self.storage.session() as session, session.transaction() as scope:
            schema = session.settings_schema_reader(
                _settings_schema_activation_resolver(
                    plugin_source_roots=(self.catalog,),
                    plugin_id=fixture.PLUGIN_ID,
                )
            )
            artifact = schema()
            PluginSettingsService(
                settings=session.settings,
                events=session.events,
                transactions=session.transactions,
            ).replace_in_current_transaction(
                scope=scope,
                schema_artifact=artifact,
                document=validate_plugin_settings_document(
                    {"storage_mode": "local"}, artifact.schema
                ),
                expected_revision=None,
                actor_id=None,
                current_schema_artifact=schema,
            )
        self.bind_presentation()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            expected = session.settings.get(plugin_id=fixture.PLUGIN_ID)
        response = self.client.get(AUTHORITY_API, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        (inspected,) = response.json()["authorities"]
        self.assertEqual(inspected["settings_revision"], expected.revision)
        self.assertEqual(inspected["selected_mode_id"], "local")
        self.assertTrue(inspected["modes"][0]["ready"])
        with self.authority_endpoint._ceremony._record_storage.snapshot() as session:
            self.assertEqual(session.settings.get(plugin_id=fixture.PLUGIN_ID), expected)
        self.edit_projection(
            "UPDATE settings SET value_json=? WHERE scope_id=? AND scope_type=?",
            ('{"invalid":"synthetic-sensitive-driver-detail"}', fixture.PLUGIN_ID, "plugin"),
        )
        unavailable = self.client.get(AUTHORITY_API, headers=AUTHORIZATION)
        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertNotIn("synthetic-sensitive-driver-detail", unavailable.text)

    def test_authority_inspection_rejects_a_substituted_personal_principal(self):
        self.prepare()
        self.bind_presentation()
        self.assertEqual(self.client.get(AUTHORITY_API, headers=AUTHORIZATION).status_code, 200)
        storage = self.authority_endpoint._ceremony._record_storage
        foreign = replace(storage.principal, principal_id=str(uuid4()))
        with patch.object(storage, "principal", foreign):
            response = self.client.get(AUTHORITY_API, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("authorities", response.json())


class SQLiteSelectedRecordPresentationTests(SelectedRecordPresentationContract, unittest.TestCase):
    setUp = records.SQLiteSelectedRecordRetrievalTests.setUp
    prepare_record_schema = records.SQLiteSelectedRecordRetrievalTests.prepare_record_schema


class PostgreSQLSelectedRecordPresentationTests(
    SelectedRecordPresentationContract, SelectedPostgreSQLRecordFixture
):
    pass
