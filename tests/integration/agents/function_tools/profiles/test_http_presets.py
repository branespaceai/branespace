"""Authenticated real-interface profile lifecycle and rejection-before-input checks."""

from __future__ import annotations

import json as json
import unittest
from contextlib import closing
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.composition import (
    AppSequentialAgentRunCompositionPresetEndpoint,
)
from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tool_grants import (
    AppFunctionToolGrantReviews,
)
from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.agents.sequential_presets.contracts import (
    SequentialAgentRunCompositionPresetEndpointConflict,
    SequentialAgentRunCompositionPresetEndpointOutcomeUnknown,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_authority as grant_fixture,
)
from tests.integration.agents.function_tools.profiles import test_preset_commands as command_fixture
from tests.support.http.agent_presets import (
    OPAQUE,
    _RecordingEndpoint,
    body,
    services,
)
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.support.substrate.home import sqlite_storage_provider

PATH = "/api/v1/agent-run-sequential-function-tool-composition-presets"
OPTIONS = "/api/v1/agent-run-sequential-function-tool-options"
LEGACY_PATH = "/api/v1/agent-run-sequential-composition-presets"
ID = "preset_" + "1" * 32
REVISION = "rev_" + "2" * 32
AUTHORIZATION = {"Authorization": "Bearer fixture-local-authority"}


class FunctionToolHttpLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.fixture = command_fixture.FunctionToolPresetCommandTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.endpoint = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(self.fixture.home),
            app_home=self.fixture.home,
            plugin_source_roots=(self.fixture.root,),
            mounted_runtime=self.fixture.mounted,
        )
        self.addCleanup(self.endpoint.close)
        legacy = self.enterContext(
            AppSequentialAgentRunCompositionPresetEndpoint(
                app_home=self.fixture.home,
                plugin_source_roots=(self.fixture.root,),
                mounted_runtime=self.fixture.mounted,
            )
        )
        self.client = TestClient(
            create_asgi_app(services=services(self.endpoint, legacy=legacy)), headers=AUTHORIZATION
        )
        self.addCleanup(self.client.close)

    def options(self, current=None, *, execution_profile=FUNCTION_TOOLS_PROFILE):
        params = {
            "model_provider_id": command_fixture.MODEL_PROVIDER,
            "model_id": command_fixture.MODEL_ID,
            "execution_profile": execution_profile,
        }
        if current:
            params.update(preset_id=current["preset_id"], preset_revision=current["revision"])
        response = self.client.get(OPTIONS, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def create(self):
        options = self.options()
        response = self.client.post(
            PATH,
            json={
                **self.fixture.body(),
                "tool_options_snapshot_id": options["tool_options_snapshot_id"],
                "tool_binding_ids": [
                    options["options"][1]["binding_id"],
                    options["options"][0]["binding_id"],
                ],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()["preset"]

    def test_profile_reads_honor_the_history_passed_to_server_composition(self):
        from dataclasses import replace
        from uuid import uuid4

        from branespace.app.server.features.agents.agent_runs.composition import (
            compose_agent_run_metadata_endpoints,
        )
        from branespace.app.services.agents.sequential_presets.storage import (
            SequentialProfileStorage,
        )

        created = self.create()
        before = self.fixture.events()
        provider = sqlite_storage_provider(self.fixture.home)
        current = self.fixture.mounted.loading_result._publication_metadata.history
        other = replace(current, anchor_id=str(uuid4()), anchor_digest="a" * 64)
        for history, expected in ((current, 200), (other, 503)):
            with self.subTest(expected=expected):
                endpoints = compose_agent_run_metadata_endpoints(
                    self.fixture.home,
                    (self.fixture.root,),
                    self.fixture.mounted,
                    storage_provider=provider,
                    expected_history=history,
                    computer_process_gates=None,
                    sequential_storage_context=SequentialProfileStorage(provider),
                )
                with (
                    closing(endpoints["function_tool_preset_endpoint"]) as tools,
                    closing(
                        endpoints["sequential_agent_run_composition_preset_endpoint"]
                    ) as legacy,
                    TestClient(create_asgi_app(services=services(tools, legacy=legacy))) as client,
                ):
                    reply = client.get(f"{PATH}/{created['preset_id']}", headers=AUTHORIZATION)
                    self.assertEqual(reply.status_code, expected)
                    if expected == 200:
                        self.assertEqual(reply.json(), created)
        self.assertEqual(self.fixture.events(), before)

    def test_existing_agent_can_add_tools_in_place_and_share_the_agent_default(self):
        with closing(connect_database(database_path(self.fixture.home))) as connection:
            service = SequentialAgentRunCompositionPresetService(
                presets=SQLiteSequentialAgentRunCompositionPresetStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            original = service.create(
                preset_id=ID,
                document=command_fixture._document_v5(
                    display_name="Existing Agent", selection_digit="a"
                ),
                timestamp=command_fixture.TIME,
                **command_fixture.ORIGIN,
            ).record
        default = self.client.put(
            f"{LEGACY_PATH}/default",
            json={
                "preset_id": ID,
                "expected_revision": original.revision,
            },
        )
        self.assertEqual(default.status_code, 200, default.text)
        options = self.options({"preset_id": ID, "revision": original.revision})
        request = self.fixture.body() | {
            "display_name": "Existing Agent",
            "expected_revision": original.revision,
            "tool_options_snapshot_id": options["tool_options_snapshot_id"],
            "tool_binding_ids": [options["options"][0]["binding_id"]],
        }
        response = self.client.put(f"{PATH}/{ID}", json=request)
        self.assertEqual(response.status_code, 200, response.text)
        upgraded = response.json()["preset"]
        self.assertEqual(upgraded["preset_id"], original.preset_id)
        self.assertEqual(upgraded["created_at"], original.created_at)
        self.assertNotEqual(upgraded["revision"], original.revision)
        self.assertEqual(self.client.get(PATH).json()["presets"], [upgraded])
        catalog = self.client.get(LEGACY_PATH).json()
        self.assertEqual(catalog["presets"], [])
        self.assertEqual(catalog["default"]["preset_revision"], upgraded["revision"])
        self.assertEqual(self.client.put(f"{PATH}/{ID}", json=request).status_code, 409)
        cleared = self.client.request(
            "DELETE",
            f"{LEGACY_PATH}/default",
            json={
                "expected_preset_id": ID,
                "expected_preset_revision": upgraded["revision"],
            },
        )
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIsNone(cleared.json()["default"])
        chosen = self.client.put(
            f"{LEGACY_PATH}/default",
            json={
                "preset_id": ID,
                "expected_revision": upgraded["revision"],
            },
        )
        self.assertEqual(chosen.status_code, 200, chosen.text)
        self.assertFalse(self.fixture.computer_calls.exists())

    def test_snapshot_and_revision_conflicts_leave_durable_profile_unchanged(self):
        created = self.create()
        options = self.options()  # A create snapshot cannot replace an existing profile.
        response = self.client.put(
            f"{PATH}/{created['preset_id']}",
            json={
                **self.fixture.body(),
                "expected_revision": created["revision"],
                "tool_options_snapshot_id": options["tool_options_snapshot_id"],
                "tool_binding_ids": [],
            },
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.client.get(f"{PATH}/{created['preset_id']}").json(), created)
        self.assertEqual(len(self.fixture.events()), len(self.fixture.before) + 1)

    def test_catalog_surfaces_keep_exact_documents_and_share_the_agent_default(self):
        created = self.create()
        legacy = self.client.get(LEGACY_PATH)
        self.assertEqual(legacy.status_code, 200, legacy.text)
        self.assertEqual(legacy.json()["presets"], [])
        self.assertEqual(legacy.json()["default"], None)
        self.assertEqual(self.client.get(f"{LEGACY_PATH}/{created['preset_id']}").status_code, 404)
        deleted = self.client.request(
            "DELETE",
            f"{LEGACY_PATH}/{created['preset_id']}",
            json={"expected_revision": created["revision"]},
        )
        self.assertNotEqual(deleted.status_code, 200)
        default = self.client.put(
            f"{LEGACY_PATH}/default",
            json={"preset_id": created["preset_id"], "expected_revision": created["revision"]},
        )
        self.assertEqual(default.status_code, 200, default.text)
        self.assertEqual(self.client.get(f"{PATH}/{created['preset_id']}").json(), created)
        self.assertEqual(len(self.fixture.events()), len(self.fixture.before) + 2)

    def test_closing_endpoint_invalidates_selection_without_hiding_saved_intent(self):
        created = self.create()
        self.endpoint.close()
        self.assertEqual(
            self.client.get(
                OPTIONS,
                params={
                    "model_provider_id": command_fixture.MODEL_PROVIDER,
                    "model_id": command_fixture.MODEL_ID,
                    "execution_profile": FUNCTION_TOOLS_PROFILE,
                },
            ).status_code,
            503,
        )
        self.assertEqual(self.client.get(f"{PATH}/{created['preset_id']}").json(), created)


class FunctionToolHttpGuardTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = _RecordingEndpoint()
        self.services = services(self.endpoint)
        self.client = TestClient(create_asgi_app(services=self.services), headers=AUTHORIZATION)
        self.addCleanup(self.client.close)

    def test_queries_bodies_and_idempotency_are_explicit(self):
        for method, path, values in (
            ("GET", OPTIONS + "?model_id=m&model_id=n&model_provider_id=p", {}),
            ("GET", OPTIONS + "?model_id=m&model_provider_id=p&preset_id=" + ID, {}),
            ("GET", OPTIONS + "?model_id=m&model_provider_id=p&private-sentinel=x", {}),
            ("GET", PATH + "?unknown=x", {}),
            ("GET", PATH + "?limit=1&limit=2", {}),
            ("GET", PATH + "/" + ID + "?unknown=x", {}),
            ("GET", PATH + "/" + ID + "/tool-leaf-dependents?limit=1&limit=2", {}),
            ("GET", PATH + "/" + ID + "/tool-leaf-dependents?limit=01", {}),
            ("GET", PATH + "/" + ID + "/tool-leaf-dependents?limit=101", {}),
            ("GET", PATH + "/" + ID + "/tool-leaf-dependents?limit=true", {}),
            ("GET", PATH + "/" + ID + "/tool-leaf-dependents", {"content": "{}"}),
            ("GET", PATH, {"content": "{}"}),
            ("POST", PATH + "?unknown=x", {"json": body()}),
            (
                "PUT",
                PATH + "/" + ID + "?unknown=x",
                {"json": body() | {"expected_revision": REVISION}},
            ),
            ("DELETE", PATH + "/" + ID + "?unknown=x", {"json": {"expected_revision": REVISION}}),
            ("POST", PATH, {"json": body(), "headers": {"Idempotency-Key": "unused"}}),
        ):
            with self.subTest(method=method, path=path):
                response = self.client.request(method, path, **values)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(self.endpoint.calls, [])

    def test_access_status_accepts_the_full_exact_run_limit_range(self):
        params = dict(
            expected_revision=REVISION,
            computer_allowance=2**53 - 1,
            delegation_lifetime_seconds=86400,
        )
        headers = {"Branespace-Presenter-Session-Id": OPAQUE}
        path = f"{PATH}/{ID}/access-status"
        result = dict(
            preset_id=ID,
            preset_revision=REVISION,
            presenter_session_id=OPAQUE,
            computer_allowance=params["computer_allowance"],
            delegation_lifetime_seconds=86400,
            pending_permissions=0,
        )
        with patch.object(self.endpoint, "inspect_access_status", return_value=result) as status:
            response = self.client.get(path, params=params, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), result)
            self.assertEqual(status.call_args.kwargs["computer_allowance"], 2**53 - 1)
            invalid = self.client.get(
                path, params=params | {"computer_allowance": 2**53}, headers=headers
            )
            self.assertEqual(invalid.status_code, 422)
            status.assert_called_once()

    def test_unknown_conflict_and_unhandled_errors_are_sanitized_and_no_store(self):
        for error, code, phrase in (
            (
                SequentialAgentRunCompositionPresetEndpointConflict("private-sentinel"),
                409,
                "refresh",
            ),
            (
                SequentialAgentRunCompositionPresetEndpointOutcomeUnknown("private-sentinel"),
                503,
                "outcome is unknown",
            ),
            (RuntimeError("private-sentinel"), 503, "unavailable"),
        ):
            self.endpoint.error = error
            response = self.client.post(PATH, json=body())
            self.assertEqual(response.status_code, code, response.text)
            self.assertIn(phrase, response.text)
            self.assertNotIn("private-sentinel", response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
        response = self.client.patch(PATH, json={})
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.headers["cache-control"], "no-store")


class FunctionToolGrantHttpTests(unittest.TestCase):
    def setUp(self):
        self.f = grant_fixture.RemoteFunctionToolAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.origin = "http://127.0.0.1:18873"
        self.scope = f"app_home:{self.f.profile.home}"
        generation = self.f.profile.mounted_runtime.computer_resources.host_generation_id
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=self.origin,
            actor_id="local.node.operator",
            authority_scope=self.scope,
        )
        self.addCleanup(self.registry.close)
        session = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=self.registry.handoff_code),
            shell_origin=self.origin,
            actor_id="local.node.operator",
            authority_scope=self.scope,
            host_generation_id=generation,
        )
        self.endpoint = AppFunctionToolGrantReviews(
            home=self.f.profile.home,
            plugin_source_roots=self.f.profile.source_roots,
            mounted_runtime=self.f.profile.mounted_runtime,
            remote_catalog=self.f.catalog,
            presenter_registry=self.registry,
            shell_origin=self.origin,
        )
        self.addCleanup(self.endpoint.close)
        self.headers = AUTHORIZATION | {
            "Origin": self.origin,
            "Branespace-Presenter-Session-Id": session.presenter_session_id,
        }
        self.client = TestClient(
            create_asgi_app(
                services=services(
                    self.endpoint,
                    verifier=FakeAuthorityVerifier(authority_scope=self.scope),
                )
            ),
            headers=self.headers,
        )
        self.addCleanup(self.client.close)
        self.path = PATH + "/" + self.f.profile.record.preset_id + "/grant-requirements"
        self.query = dict(
            expected_revision=self.f.profile.record.revision,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
        )
