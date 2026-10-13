"""Real source-management HTTP and canonical inventory, without network effects."""

from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch
from uuid import uuid4

from starlette.requests import ClientDisconnect, Request

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceOutcomeUnknown,
)
from branespace.data_layer.sqlite.governance.connections.remote_sources import (
    SQLiteRemoteSourceStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.integration.extensions.mcp_gateway.clients import test_custom_sources as fixture
from tests.integration.extensions.mcp_gateway.commands import (
    test_http_client_selection as http_fixture,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.substrate.home import sqlite_storage_provider

PATH = "/api/v1/agent-tool-remote-sources"


class RemoteSourceHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.CustomRemoteSourceTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fixture.CustomRemoteSourceTests.tearDownClass()

    def setUp(self):
        self.f = fixture.CustomRemoteSourceTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        mounted = mount_plugin_runtime(
            home=self.f.home, loading_result=self.f.runtime, source_roots=self.f.roots
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        self.profiles = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(self.f.home),
            app_home=self.f.home,
            plugin_source_roots=self.f.roots,
            mounted_runtime=mounted,
        )
        self.addCleanup(self.profiles.close)
        self.client = self.http()
        self.body = dict(
            connection_id=self.f.connection.connection_id,
            public_name="HTTP custom source",
            endpoint_setting_field=self.f.content["endpoint_setting_field"],
            authentication_class="none",
            idempotency_key=str(uuid4()),
        )

    def http(self, *, allowed=True):
        return http_fixture.RemoteClientHttpTests.http(self, self.profiles, allowed=allowed)

    def create(self):
        response = self.client.post(PATH, json=self.body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()["source"]

    @staticmethod
    def transition(source):
        return {"expected_revision": source["revision"], "idempotency_key": str(uuid4())}

    def test_disconnected_inventory_request_is_a_safe_client_error_without_owner_dispatch(self):
        async def disconnected(_request):
            yield b""
            raise ClientDisconnect()

        before = last_event_sequence(self.f.home)
        with (
            patch.object(Request, "stream", disconnected),
            patch.object(self.profiles.remote_tools, "list_sources") as owner,
        ):
            response = self.client.get(PATH)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(), {"detail": "Request disconnected before validation completed."}
        )
        owner.assert_not_called()
        self.assertEqual(last_event_sequence(self.f.home), before)
        self.assertEqual(self.client.get(PATH).status_code, 200)

    def test_http_lifecycle_derives_metadata_and_repeated_create_keeps_deleted_intent(self):
        before = last_event_sequence(self.f.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("source HTTP performed DNS")):
            source = self.create()
            self.assertEqual(source["origin_class"], "custom_brane")
            self.assertEqual(source["state"], "active")
            path = PATH + "/" + source["source_id"]
            read = self.client.get(path)
            self.assertEqual(read.json(), source)
            query = {"connection_id": self.body["connection_id"]}
            options = self.client.get(path + "/remote-client-options", params=query)
            self.assertEqual(options.status_code, 200, options.text)
            reviewed = options.json()
            updated = self.client.put(
                path, json=self.body | self.transition(source) | {"public_name": "Changed name"}
            )
            self.assertEqual(updated.status_code, 200, updated.text)
            source = updated.json()["source"]
            stale = self.client.put(
                path + "/remote-client-binding",
                json=query
                | {
                    "expected_revision": 0,
                    "idempotency_key": str(uuid4()),
                    "remote_client_options_snapshot_id": reviewed[
                        "remote_client_options_snapshot_id"
                    ],
                    "option_id": reviewed["options"][0]["option_id"],
                },
            )
            self.assertEqual(stale.status_code, 409, stale.text)
            disabled = self.client.post(path + "/disable", json=self.transition(source))
            self.assertEqual(disabled.status_code, 200, disabled.text)
            source = disabled.json()["source"]
            self.assertEqual(source["state"], "disabled")
            refused = self.client.put(path, json=self.body | self.transition(source))
            self.assertEqual(refused.status_code, 409, refused.text)
            deleted = self.client.request("DELETE", path, json=self.transition(source))
            self.assertEqual(deleted.status_code, 200, deleted.text)
            source = deleted.json()["source"]
            self.assertEqual((source["state"], source["revision"]), ("deleted", 4))
            duplicate = self.client.post(PATH, json=self.body)
            self.assertEqual(duplicate.status_code, 200, duplicate.text)
            self.assertTrue(duplicate.json()["duplicate"])
            self.assertEqual(duplicate.json()["source"], source)
            for response in (read, updated, disabled, deleted, duplicate):
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("https://", response.text)
                self.assertNotIn("secret_refs", response.text)
                self.assertNotIn("digest", response.text)
        self.assertEqual(last_event_sequence(self.f.home), before + 4)

    def test_inventory_pages_canonical_sources_and_refuses_a_missing_projection(self):
        source = self.create()
        before = last_event_sequence(self.f.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("inventory performed DNS")):
            whole = self.client.get(PATH)
            self.assertEqual(whole.status_code, 200, whole.text)
            expected = whole.json()["sources"]
            self.assertTrue(
                any(
                    item["origin_class"] == "plugin_facet" and item["connection_id"] is None
                    for item in expected
                )
            )
            self.assertIn(source, expected)
            actual, cursor = [], None
            for _ in range(len(expected) + 1):
                query = {"limit": 1} | ({} if cursor is None else {"after_source_id": cursor})
                response = self.client.get(PATH, params=query)
                self.assertEqual(response.status_code, 200, response.text)
                page = response.json()
                self.assertEqual(page["returned_count"], len(page["sources"]))
                actual.extend(page["sources"])
                cursor = page["next_after_source_id"]
                if cursor is None:
                    break
            self.assertEqual(actual, expected)
            self.assertEqual(
                [item["source_id"] for item in actual], sorted(item["source_id"] for item in actual)
            )
            missing = self.client.get(PATH + "/" + str(uuid4()))
            self.assertEqual(missing.status_code, 404, missing.text)
        self.assertEqual(last_event_sequence(self.f.home), before)
        with self.f.database() as database:
            database.execute(
                "DELETE FROM agent_tool_remote_sources WHERE source_brane_id = ?",
                (source["source_id"],),
            )
        unavailable = self.client.get(PATH)
        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertNotIn(source["public_name"], unavailable.text)
        with self.f.database() as database:
            transactions = SQLiteUnitOfWork(database)
            with transactions.transaction() as scope:
                SQLiteRemoteSourceStore(database, transactions=transactions).rebuild(
                    scope=scope, source_brane_id=source["source_id"]
                )
        self.assertEqual(self.client.get(PATH).json(), whole.json())
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_authority_and_closed_fields_precede_commands_and_plugin_sources_are_read_only(self):
        denied = self.http(allowed=False)
        for method, suffix in (
            ("GET", ""),
            ("POST", ""),
            ("GET", "/invalid"),
            ("PUT", "/invalid"),
            ("POST", "/invalid/disable"),
            ("DELETE", "/invalid"),
        ):
            with patch(http_fixture.ROUTES + ".parse_bounded_json_body") as parser:
                response = denied.request(
                    method, PATH + suffix + "?private=fixture-private", content="{"
                )
                self.assertEqual(response.status_code, 401, response.text)
                parser.assert_not_called()
        before = last_event_sequence(self.f.home)
        with patch.object(
            self.profiles.remote_tools,
            "create_source",
            side_effect=AssertionError("invalid source ran"),
        ):
            for fields in (
                {"endpoint": "fixture-private"},
                {"secret_refs": {}},
                {"content": {}},
                {"connection_type_declaration_digest": "fixture-private"},
                {"source_id": str(uuid4())},
                {"command_origin": "local.cli"},
                {"authentication_class": "unsupported"},
            ):
                response = self.client.post(PATH, json=self.body | fields)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertNotIn("fixture-private", response.text)
        for limit in ("0", "01", "-1", "101", "1.0", "true"):
            response = self.client.get(PATH, params={"limit": limit})
            self.assertEqual(response.status_code, 422, response.text)
        declared = self.client.get(PATH).json()["sources"]
        plugin = next(item for item in declared if item["origin_class"] == "plugin_facet")
        response = self.client.put(
            PATH + "/" + plugin["source_id"], json=self.body | {"expected_revision": 1}
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_uncertain_source_commit_has_a_fixed_inspection_response(self):
        with patch.object(
            self.profiles.remote_tools._source_commands,
            "create",
            side_effect=CustomRemoteSourceOutcomeUnknown("fixture-private"),
        ):
            response = self.client.post(PATH, json=self.body)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("outcome is unknown", response.text)
        self.assertNotIn("fixture-private", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
