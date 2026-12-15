"""Rehearse saved MCP Profile expiry and recovery through the real HTTP owners."""

from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    FunctionToolRunRolesUnavailable,
    prepare_function_tool_web_roles,
)
from branespace.app.services.agents.tools.preparation.selection import tool_selection_metadata
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    SQLiteCatalogOperationStore,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tools.profiles import test_http_presets as fixture
from tests.support.extensions.mcp_gateway import catalog_grant_command, fault_server, reply, tool
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.support.substrate.home import sqlite_storage_provider


class SavedCatalogHttpRecoveryTests(unittest.TestCase):
    def test_existing_grant_refresh_restores_permissions_and_new_run_roles_without_profile_edit(
        self,
    ):
        saved = self.exercise_refresh([tool("first"), tool("second")])
        before = tool_selection_metadata(saved)
        release = {
            "activated_manifest_digest",
            "runtime_artifact_revision",
            "remote_client_binding_digest",
            "agent_tool_policy_digest",
        }
        # Description is displayed and compared separately in the Shell.
        description = {"public_description", "observed_remote_definition_digest"}
        for field in saved:
            with self.subTest(field=field):
                current = tool_selection_metadata({**saved, field: "changed"})
                same_scope = before["tool_scope_digest"] == current["tool_scope_digest"]
                if field in release | description:
                    self.assertFalse(same_scope)
                self.assertEqual(
                    before["gateway_renewal_digest"] == current.get("gateway_renewal_digest"),
                    same_scope or field in release | description,
                )

    def test_unselected_catalog_addition_preserves_profile_and_grants_without_renewing_old_run(
        self,
    ):
        self.exercise_refresh([tool("first"), tool("second"), tool("unselected")])

    def open_profile(self):
        # The existing fixture saves a real two-tool Profile using the staged
        # gateway. Compose fresh HTTP owners to discard discovery-memory custody.
        f = fixture.FunctionToolGrantHttpTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        endpoint = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(f.f.profile.home),
            app_home=f.f.profile.home,
            plugin_source_roots=f.f.profile.source_roots,
            mounted_runtime=f.f.profile.mounted_runtime,
            presenter_registry=f.registry,
            shell_origin=f.origin,
        )
        self.addCleanup(endpoint.close)
        client = TestClient(
            create_asgi_app(
                services=replace(
                    fixture.services(
                        endpoint, verifier=FakeAuthorityVerifier(authority_scope=f.scope)
                    ),
                    remote_tool_endpoint=endpoint.remote_tools,
                )
            ),
            headers=f.headers,
        )
        self.addCleanup(client.close)
        profile_path = fixture.PATH + "/" + f.f.profile.record.preset_id

        def get(path, query=None):
            response = client.get(path, params=query)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        return f, endpoint, client, profile_path, get

    def authorize(self, f, client, get):
        review = get(f.path, f.query)
        authorized = client.post(
            f.path + "/authorize-all",
            json={
                "grant_requirements_snapshot_id": review["grant_requirements_snapshot_id"],
                "expected_preset_revision": review["preset_revision"],
                "idempotency_key": str(uuid4()),
            },
        )
        self.assertEqual(authorized.status_code, 200, authorized.text)

    def test_gateway_renewal_needs_prior_catalog_agent_and_leaf_grants(self):
        f, _, client, path, get = self.open_profile()

        def eligible():
            saved = get(path)["function_tool_bindings"]
            self.assertTrue(all(row["connection_id"] for row in saved))
            return ["gateway_renewal_digest" in row for row in saved]

        self.assertEqual(eligible(), [False, False])
        for role in ("agent_use", "leaf_effect"):
            self.authorize(f, client, get)
            self.assertEqual(eligible(), [True, True])
            review = get(f.path, f.query)
            row = next(item for item in review["requirements"] if item["role"] == role)
            response = client.post(
                f.path + "/" + row["requirement_id"] + "/revoke",
                json=dict(
                    expected_preset_revision=review["preset_revision"],
                    expected_grant_revision=row["grant_revision"],
                    idempotency_key=str(uuid4()),
                ),
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(eligible(), [False, True])
        with patch(
            "branespace.app.services.agents.tools.authority.grants.read_current_grant_set",
            side_effect=ValueError,
        ):
            self.assertEqual(eligible(), [False, False])
        catalog_grant_command(
            f.f.authority,
            action="revoke",
            authority_requirement_id=f.f.command["authority_requirement_id"],
        )
        self.assertEqual(eligible(), [False, False])

    def exercise_refresh(self, refreshed_tools):
        f, endpoint, client, profile_path, get = self.open_profile()
        saved_binding = f.f.profile.record.document.function_tool_bindings.bindings[0].payload
        source_path = "/api/v1/agent-tool-remote-sources/" + saved_binding["source_id"]

        def grant_state(review):
            return [
                (item["role"], item["grant_status"], item["grant_revision"])
                for item in review["requirements"]
            ]

        self.authorize(f, client, get)
        initial_permissions = grant_state(get(f.path, f.query))
        self.assertTrue(all(state == "active" for _, state, _ in initial_permissions))
        with patch.object(
            SQLiteCatalogOperationStore,
            "historical_observation_at",
            autospec=True,
            side_effect=SQLiteCatalogOperationStore.historical_observation_at,
        ) as historical_read:
            initial_profile = get(profile_path)
        self.assertEqual(historical_read.call_count, 1)
        self.assertEqual(
            historical_read.call_args.args[1], saved_binding["observed_catalog_revision"]
        )
        # A contributed source can serve several connections. HTTP projects the
        # original exact connection; it does not restore old discovery contents.
        selected_connection = f.f.authority.inspect_requirement(
            authority_requirement_id=f.f.command["authority_requirement_id"]
        )
        self.assertEqual(len(initial_profile["function_tool_bindings"]), 2)
        for binding in initial_profile["function_tool_bindings"]:
            self.assertEqual(binding["connection_id"], selected_connection.connection_id)
            self.assertIsNone(binding["catalog_operation_id"])
        connection_query = {
            "connection_id": initial_profile["function_tool_bindings"][0]["connection_id"]
        }
        initial_profiles = get(fixture.PATH)
        self.assertEqual(len(initial_profiles["presets"]), 1)
        initial_catalog_authority = get(source_path + "/catalog-authority", connection_query)
        self.assertEqual(initial_catalog_authority["grant_status"], "active")
        initial_events = f.f.harness.events.list_events()
        selectors = f.f.role_selectors(remote_catalog=endpoint.remote_tools.catalog) | {
            "verified_authority_scope": f.scope,
            "shell_origin": f.origin,
            "presenter_registry": f.registry,
            "presenter_session_id": f.headers["Branespace-Presenter-Session-Id"],
        }
        with prepare_function_tool_web_roles(**selectors) as old_roles:
            old_roles.require_current()
            original_binding = old_roles.binding
            original_profile = old_roles.profile.record
            future = f.f.observation.expires_at_epoch_ms * 1_000_000
            with patch("time.time_ns", return_value=future):
                self.assertEqual(get(profile_path), initial_profile)
                unavailable = client.get(f.path, params=f.query)
                self.assertEqual(unavailable.status_code, 409, unavailable.text)
                self.assertEqual(unavailable.json(), {"detail": "profile_catalog_expired"})
                self.assertEqual(f.f.harness.events.list_events(), initial_events)

                current_authority = get(source_path + "/catalog-authority", connection_query)
                self.assertEqual(current_authority["grant_status"], "active")
                with fault_server(
                    f.f.http,
                    lambda body, _: reply(body, {"tools": refreshed_tools}),
                ) as requests:
                    refreshed = client.post(
                        source_path + "/catalog-operations",
                        json={
                            **connection_query,
                            "authority_requirement_id": current_authority[
                                "authority_requirement_id"
                            ],
                            "expected_selection_revision": current_authority["selection_revision"],
                            "expected_grant_revision": current_authority["grant_revision"],
                            "idempotency_key": str(uuid4()),
                        },
                    )
                self.assertEqual(refreshed.status_code, 200, refreshed.text)
                self.assertEqual(refreshed.json()["status"], "observed")
                self.assertEqual(len(requests), 1)
                after_refresh = f.f.harness.events.list_events()
                self.assertEqual(
                    [event.event_type for event in after_refresh[len(initial_events) :]],
                    [
                        "kernel.agent_tool.catalog.reserved",
                        "kernel.agent_tool.catalog.dispatch_started",
                        "kernel.agent_tool.catalog.observed",
                    ],
                )

                with patch(
                    "socket.getaddrinfo", side_effect=AssertionError("Preparation rediscovered")
                ):
                    preview = get(
                        fixture.OPTIONS,
                        {
                            "purpose": "preview",
                            "remote_catalog_operation_ids": refreshed.json()["operation_id"],
                            "preset_revision": initial_profile["revision"],
                            "preset_id": initial_profile["preset_id"],
                            "model_provider_id": initial_profile["model_provider_id"],
                            "model_id": initial_profile["model_id"],
                            "execution_profile": initial_profile["execution_profile"],
                        },
                    )
                    renewal = {
                        row["selection_key"]: row["gateway_renewal_digest"]
                        for row in preview["options"]
                        if row["source_class"] == "remote_mcp"
                    }
                    for row in initial_profile["function_tool_bindings"]:
                        self.assertEqual(
                            row["gateway_renewal_digest"], renewal[row["selection_key"]]
                        )
                    self.assertEqual(grant_state(get(f.path, f.query)), initial_permissions)
                    self.assertEqual(get(profile_path), initial_profile)
                    self.assertEqual(get(fixture.PATH), initial_profiles)
                    final_authority = get(source_path + "/catalog-authority", connection_query)
                    for key in ("selection_revision", "grant_revision", "authority_scope_digest"):
                        self.assertEqual(final_authority[key], initial_catalog_authority[key])
                    with prepare_function_tool_web_roles(**selectors) as fresh_roles:
                        fresh_roles.require_current()
                        self.assertEqual(fresh_roles.binding, original_binding)
                        self.assertEqual(fresh_roles.profile.record, original_profile)
                    # A new preparation may use the new readiness witness; an
                    # already-prepared Run does not inherit the renewed lifetime.
                    with self.assertRaises(FunctionToolRunRolesUnavailable):
                        old_roles.require_current()
                self.assertEqual(f.f.harness.events.list_events(), after_refresh)
        self.assertEqual(f.f.harness.requests(), [])
        self.assertFalse(f.f.harness.computer_calls.exists())
        return saved_binding
