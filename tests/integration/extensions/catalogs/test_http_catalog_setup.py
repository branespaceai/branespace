"""HTTP setup discovers a catalog and saves explicit remote and typed Profile tools."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.governance.connections import create_connection
from tests.integration.agents.function_tools.profiles import (
    test_http_presets as profile_http,
)
from tests.integration.agents.function_tools.profiles import (
    test_preset_commands as profile_fixture,
)
from tests.integration.agents.function_tools.profiles import (
    test_remote_catalog_options as fixture,
)
from tests.integration.extensions.mcp_gateway.commands import (
    test_http_client_selection as client_http,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import fault_server, reply, tool
from tests.support.substrate.home import sqlite_storage_provider


class HttpCatalogSetupTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.RemoteCatalogProfileOptionsTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.profiles = self.endpoint()
        self.client = self.http(self.profiles)
        connection = create_connection(
            storage_provider=sqlite_storage_provider(self.f.home),
            home=self.f.home,
            plugin_source_roots=(self.f.root,),
            connection_type_id=fixture.SOURCE + ".public",
            display_name="HTTP setup fixture",
            settings={"endpoint": "https://mcp.example/endpoint"},
            secret_refs={},
            command_origin="local.cli",
        )
        self.base = "/api/v1/agent-tool-remote-sources/" + fixture.SOURCE + ".source.public"
        self.query = {"connection_id": connection.connection_id}
        self.model_query = {
            "model_provider_id": fixture.MODEL_PROVIDER,
            "model_id": fixture.MODEL_ID,
            "execution_profile": fixture.FUNCTION_TOOLS_PROFILE,
        }

    def endpoint(self):
        endpoint = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(self.f.home),
            app_home=self.f.home,
            plugin_source_roots=(self.f.root,),
            mounted_runtime=self.f.mounted,
        )
        self.addCleanup(endpoint.close)
        return endpoint

    def http(self, profiles, *, allowed=True):
        return client_http.RemoteClientHttpTests.http(self, profiles, allowed=allowed)

    def review(self):
        response = self.client.get(self.base + "/catalog-authority", params=self.query)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def command(self, review):
        return dict(
            self.query,
            authority_requirement_id=review["authority_requirement_id"],
            expected_selection_revision=review["selection_revision"],
            expected_grant_revision=review["grant_revision"],
            idempotency_key=str(uuid4()),
        )

    def choose_and_authorize(self):
        options = self.client.get(self.base + "/remote-client-options", params=self.query)
        self.assertEqual(options.status_code, 200, options.text)
        values = options.json()
        self.assertEqual(values["selection_revision"], 0)
        selected = self.client.put(
            self.base + "/remote-client-binding",
            json=dict(
                self.query,
                remote_client_options_snapshot_id=values["remote_client_options_snapshot_id"],
                option_id=values["options"][0]["option_id"],
                expected_revision=0,
                idempotency_key=str(uuid4()),
            ),
        )
        self.assertEqual(selected.status_code, 200, selected.text)
        review = self.review()
        self.assertEqual(review["grant_status"], "missing")
        authorized = self.client.put(self.base + "/catalog-authority", json=self.command(review))
        self.assertEqual(authorized.status_code, 200, authorized.text)
        return self.command(self.review())

    def test_public_choose_authorize_discover_select_and_save_survives_metadata_only_restart(self):
        self.exercise_public_setup()

    def test_custom_source_http_setup_saves_exact_remote_and_typed_profile_bindings(self):
        response = self.client.post(
            "/api/v1/agent-tool-remote-sources",
            json={
                "connection_id": self.query["connection_id"],
                "public_name": "Custom HTTP MCP",
                "endpoint_setting_field": "endpoint",
                "authentication_class": "none",
                "idempotency_key": str(uuid4()),
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        source = response.json()["source"]
        self.assertEqual(source["origin_class"], "custom_brane")
        self.base = "/api/v1/agent-tool-remote-sources/" + source["source_id"]
        self.exercise_public_setup()

    def exercise_public_setup(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError("setup did DNS")):
            command = self.choose_and_authorize()
            empty = self.client.get(self.base + "/catalog-operations", params=self.query)
            self.assertEqual(empty.status_code, 200, empty.text)
            self.assertIsNone(empty.json()["operation"])
        before = last_event_sequence(self.f.home)
        with fault_server(
            self.f.http, lambda body, _: reply(body, {"tools": [tool("http-tool")]})
        ) as seen:
            discovered = self.client.post(self.base + "/catalog-operations", json=command)
        self.assertEqual(discovered.status_code, 200, discovered.text)
        observed = discovered.json()
        self.assertEqual(observed["status"], "observed")
        self.assertEqual(observed["accepted_count"], 1)
        self.assertEqual(observed["rejected_count"], 0)
        self.assertTrue(observed["catalog_available"])
        self.assertFalse(observed["duplicate"])
        self.assertEqual(len(seen), 1)
        self.assertEqual(last_event_sequence(self.f.home), before + 3)
        self.assertNotIn("catalog_canonical_json", discovered.text)
        self.assertNotIn("https://", discovered.text)
        identity = observed["operation_id"]
        with patch("socket.getaddrinfo", side_effect=AssertionError("selection did DNS")):
            inspected = self.client.get(
                self.base + "/catalog-operations/" + identity, params=self.query
            )
            self.assertEqual(inspected.json(), observed)
            latest = self.client.get(self.base + "/catalog-operations", params=self.query)
            self.assertEqual(latest.status_code, 200, latest.text)
            self.assertEqual(latest.json()["operation"], observed)
            unrelated = self.client.get(
                self.base + "/catalog-operations", params={"connection_id": "conn_" + "0" * 32}
            )
            self.assertEqual(unrelated.status_code, 200, unrelated.text)
            self.assertIsNone(unrelated.json()["operation"])
            foreign = self.client.get(
                self.base + "/catalog-operations/" + identity,
                params={"connection_id": "conn_" + "0" * 32},
            )
            self.assertEqual(foreign.status_code, 503, foreign.text)
            self.assertNotIn(identity, foreign.text)
            repeated = self.client.post(self.base + "/catalog-operations", json=command)
            self.assertTrue(repeated.json()["duplicate"])
            self.assertEqual(repeated.json()["operation_id"], identity)
            local = self.client.get(profile_http.OPTIONS, params=self.model_query)
            self.assertEqual(local.status_code, 200, local.text)
            self.assertTrue(
                all(item["source_class"] == "typed_capability" for item in local.json()["options"])
            )
            selected_query = self.model_query | {"remote_catalog_operation_ids": [identity]}
            options = self.client.get(profile_http.OPTIONS, params=selected_query)
            self.assertEqual(options.status_code, 200, options.text)
            rows = options.json()["options"]
            remote = next(item for item in rows if item["source_class"] == "remote_mcp")
            typed = next(item for item in rows if item["source_class"] == "typed_capability")
            self.assertEqual(remote["catalog_operation_id"], identity)
            self.assertEqual(remote["connection_id"], self.query["connection_id"])
            self.assertEqual(remote["source_id"], self.base.rsplit("/", 1)[1])
            self.assertTrue(remote["remote_tool_id"])
            self.assertIsNone(remote["projection_id"])
            typed_rows = [item for item in rows if item["source_class"] == "typed_capability"]
            self.assertEqual(len({item["projection_id"] for item in typed_rows}), len(typed_rows))
            for item in typed_rows:
                self.assertTrue(item["provider_id"])
                for name in ("remote_tool_id", "catalog_operation_id", "connection_id"):
                    self.assertIsNone(item[name])
            created = self.client.post(
                profile_http.PATH,
                json=profile_fixture.FunctionToolPresetCommandTests.body(self.f)
                | {
                    "tool_options_snapshot_id": options.json()["tool_options_snapshot_id"],
                    "tool_binding_ids": [remote["binding_id"], typed["binding_id"]],
                },
            )
            self.assertEqual(created.status_code, 200, created.text)
            saved = created.json()["preset"]
            for item, selected in zip(
                saved["function_tool_bindings"], (remote, typed), strict=True
            ):
                for name in ("provider_id", "projection_id", "remote_tool_id"):
                    self.assertEqual(item[name], selected[name])
                self.assertIsNone(item["catalog_operation_id"])
                self.assertEqual(item["connection_id"], selected["connection_id"])
            self.assertEqual(
                [item["source_class"] for item in saved["function_tool_bindings"]],
                ["remote_mcp", "typed_capability"],
            )
            clone = self.client.post(
                profile_http.PATH,
                json=profile_fixture.FunctionToolPresetCommandTests.body(self.f)
                | {
                    "display_name": "Another profile sharing the MCP permission",
                    "tool_options_snapshot_id": options.json()["tool_options_snapshot_id"],
                    "tool_binding_ids": [remote["binding_id"], typed["binding_id"]],
                },
            )
            self.assertEqual(clone.status_code, 200, clone.text)
            dependency_path = profile_http.PATH + "/" + saved["preset_id"] + "/tool-leaf-dependents"
            dependency_query = {
                "expected_revision": saved["revision"],
                "tool_binding_id": remote["binding_id"],
                "limit": 50,
            }
            before_dependencies = last_event_sequence(self.f.home)
            dependencies = self.client.get(dependency_path, params=dependency_query)
            self.assertEqual(dependencies.status_code, 200, dependencies.text)
            shared = dependencies.json()
            self.assertEqual(shared["tool_binding_id"], remote["binding_id"])
            self.assertEqual(shared["preset_revision"], saved["revision"])
            self.assertEqual(shared["coverage"], "active_saved_function_tool_profiles")
            self.assertTrue(shared["other_paths_may_depend"])
            self.assertEqual(shared["grant"]["risk_class"], "critical")
            self.assertEqual(
                {item["preset_id"] for item in shared["profiles"]},
                {saved["preset_id"], clone.json()["preset"]["preset_id"]},
            )
            for item in shared["profiles"]:
                self.assertEqual(
                    [tool["binding_id"] for tool in item["selections"]], [remote["binding_id"]]
                )
            for update, status in (
                ({"expected_revision": "rev_" + "0" * 32}, 409),
                ({"tool_binding_id": str(uuid4())}, 404),
                ({"tool_binding_id": typed["binding_id"]}, 503),
                ({"authority_scope": "private-sentinel"}, 422),
            ):
                rejected = self.client.get(dependency_path, params=dependency_query | update)
                self.assertEqual(rejected.status_code, status, rejected.text)
                self.assertNotIn("private-sentinel", rejected.text)
            self.assertEqual(last_event_sequence(self.f.home), before_dependencies)
            # GET withholds renewal until the saved profile's tool grants are active.
            saved_remote, saved_typed = saved["function_tool_bindings"]
            persisted_remote = saved_remote.copy()
            self.assertEqual(
                persisted_remote.pop("gateway_renewal_digest"), remote["gateway_renewal_digest"]
            )
            self.assertNotIn("gateway_renewal_digest", saved_typed)
            preset_path = profile_http.PATH + "/" + saved["preset_id"]
            before_restart = self.client.get(preset_path)
            self.assertEqual(before_restart.status_code, 200, before_restart.text)
            self.assertEqual(
                before_restart.json()["function_tool_bindings"], [persisted_remote, saved_typed]
            )
            self.profiles.close()
            restarted = self.http(self.endpoint())
            recovered = restarted.get(self.base + "/catalog-operations", params=self.query)
            self.assertEqual(recovered.status_code, 200, recovered.text)
            self.assertEqual(recovered.json()["operation"]["operation_id"], identity)
            self.assertFalse(recovered.json()["operation"]["catalog_available"])
            self.assertEqual(recovered.json()["operation"]["accepted_count"], 1)
            self.assertEqual(recovered.json()["operation"]["rejected_count"], 0)
            durable = restarted.post(self.base + "/catalog-operations", json=command)
            self.assertEqual(durable.status_code, 200, durable.text)
            self.assertTrue(durable.json()["duplicate"])
            self.assertEqual(durable.json()["status"], "observed")
            self.assertFalse(durable.json()["catalog_available"])
            self.assertEqual(durable.json()["operation_id"], identity)
            unavailable = restarted.get(profile_http.OPTIONS, params=selected_query)
            self.assertEqual(unavailable.status_code, 409, unavailable.text)
            self.assertEqual(unavailable.json(), {"detail": "connection_tools_review_required"})
            stored = restarted.get(preset_path)
            self.assertEqual(stored.status_code, 200, stored.text)
            self.assertEqual(
                stored.json()["function_tool_bindings"],
                before_restart.json()["function_tool_bindings"],
            )
            cold_dependencies = restarted.get(dependency_path, params=dependency_query)
            self.assertEqual(cold_dependencies.status_code, 200, cold_dependencies.text)
            self.assertEqual(cold_dependencies.json(), shared)
            self.assertEqual(last_event_sequence(self.f.home), before_dependencies)
        for response in (
            empty,
            discovered,
            latest,
            recovered,
            inspected,
            repeated,
            options,
            created,
            durable,
            unavailable,
            before_restart,
            stored,
            dependencies,
            cold_dependencies,
        ):
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_empty_catalog_count_is_distinct_from_rejected_discovery(self):
        command = self.choose_and_authorize()
        with fault_server(self.f.http, lambda body, _: reply(body, {"tools": []})):
            discovered = self.client.post(self.base + "/catalog-operations", json=command)
        self.assertEqual(discovered.status_code, 200, discovered.text)
        self.assertEqual(discovered.json()["status"], "observed")
        self.assertEqual(discovered.json()["accepted_count"], 0)
        self.assertEqual(discovered.json()["rejected_count"], 0)
        self.assertTrue(discovered.json()["catalog_available"])

        with fault_server(self.f.http, lambda body, _: reply(body, {"tools": False})):
            rejected = self.client.post(
                self.base + "/catalog-operations", json=self.command(self.review())
            )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["status"], "rejected")
        self.assertIsNone(rejected.json()["accepted_count"])
        self.assertIsNone(rejected.json()["rejected_count"])
        with patch("socket.getaddrinfo", side_effect=AssertionError("inspection did DNS")):
            latest = self.client.get(self.base + "/catalog-operations", params=self.query)
        self.assertEqual(latest.status_code, 200, latest.text)
        self.assertEqual(latest.json()["operation"], rejected.json())

    def test_authority_and_closed_discovery_and_catalog_selectors_precede_effects(self):
        denied = self.http(self.profiles, allowed=False)
        for method, path in (
            ("POST", "/catalog-operations"),
            ("GET", "/catalog-operations"),
            ("GET", "/catalog-operations/invalid"),
        ):
            with patch(client_http.ROUTES + ".parse_bounded_json_body") as parser:
                response = denied.request(method, self.base + path, content="{fixture-private")
                self.assertEqual(response.status_code, 401, response.text)
                parser.assert_not_called()
        command = self.choose_and_authorize()
        before = last_event_sequence(self.f.home)
        with patch.object(
            self.profiles.remote_tools,
            "discover_catalog",
            side_effect=AssertionError("invalid discovery ran"),
        ):
            for changes in (
                {"expected_grant_revision": None},
                {"expected_grant_revision": True},
                {"authority_scope": {}},
                {"endpoint": "fixture-private"},
                {"command_origin": "model"},
                {"idempotency_key": ""},
            ):
                response = self.client.post(
                    self.base + "/catalog-operations", json=command | changes
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertNotIn("fixture-private", response.text)
        with patch.object(
            self.profiles, "tool_options", side_effect=AssertionError("invalid options ran")
        ):
            for identities in (
                ["fixture-private"],
                [str(uuid4())] * 2,
                [str(uuid4()) for _ in range(17)],
            ):
                response = self.client.get(
                    profile_http.OPTIONS,
                    params=self.model_query | {"remote_catalog_operation_ids": identities},
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertNotIn("fixture-private", response.text)
        self.assertEqual(last_event_sequence(self.f.home), before)
