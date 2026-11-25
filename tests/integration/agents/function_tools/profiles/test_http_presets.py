"""Authenticated real-interface profile lifecycle and rejection-before-input checks."""

from __future__ import annotations

import asyncio
import json
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.lifespan import AppServerLifespan
from branespace.app.server.application.main import create_server_app
from branespace.app.server.features.agents.agent_runs.function_tool_inspection import (
    AppFunctionToolInspectionEndpoint,
)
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
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.sequential_presets.contracts import (
    SequentialAgentRunCompositionPresetEndpointConflict,
    SequentialAgentRunCompositionPresetEndpointOutcomeUnknown,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_schemas import (
    FunctionToolPresetCreateRequest,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_authority as grant_fixture,
)
from tests.integration.agents.function_tools.profiles import test_preset_commands as command_fixture
from tests.integration.agents.runs.composition.test_http_sequential_presets import (
    document_body,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.substrate.home import sqlite_storage_provider
from tests.system.computer.executions import lifespan_fixtures as lifespan_fixture

PATH = "/api/v1/agent-run-sequential-function-tool-composition-presets"
OPTIONS = "/api/v1/agent-run-sequential-function-tool-options"
LEGACY_PATH = "/api/v1/agent-run-sequential-composition-presets"
ID = "preset_" + "1" * 32
REVISION = "rev_" + "2" * 32
OPAQUE = "00000000-0000-4000-8000-000000000001"
AUTHORIZATION = {"Authorization": "Bearer fixture-local-authority"}


def services(endpoint, *, verifier=None, legacy=None):
    return HttpServices(
        status_service=StaticStatusService(
            KernelStatus(
                checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
            )
        ),
        local_http_command_authority_verifier=verifier or FakeAuthorityVerifier(),
        function_tool_preset_endpoint=endpoint,
        sequential_agent_run_composition_preset_endpoint=legacy,
    )


def body():
    return {
        **document_body(),
        "execution_profile": FUNCTION_TOOLS_PROFILE,
        "tool_options_snapshot_id": OPAQUE,
        "tool_binding_ids": [],
    }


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

    def test_missing_connection_tool_contents_have_an_actionable_read_error(self):
        from branespace.app.services.agents.tools.preparation.options import (
            FunctionToolConnectionOptionsUnavailable,
        )

        with patch.object(
            self.endpoint._service._catalog,
            "issue",
            side_effect=FunctionToolConnectionOptionsUnavailable,
        ):
            response = self.client.get(
                OPTIONS,
                params={
                    "model_provider_id": command_fixture.MODEL_PROVIDER,
                    "model_id": command_fixture.MODEL_ID,
                    "execution_profile": FUNCTION_TOOLS_PROFILE,
                },
            )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"detail": "connection_tools_review_required"})
        self.assertEqual(response.headers["cache-control"], "no-store")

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

    def test_catalog_create_replace_and_delete_through_real_endpoint(self):
        created = self.create()
        selected = created["function_tool_bindings"]
        self.assertEqual([item["ordinal"] for item in selected], [1, 2])
        self.assertEqual(
            set(selected[0]),
            {
                "binding_id",
                "selection_key",
                "review_digest",
                "tool_scope_digest",
                "ordinal",
                "source_class",
                "source_id",
                "provider_id",
                "projection_id",
                "remote_tool_id",
                "catalog_operation_id",
                "connection_id",
                "public_name",
                "public_description",
                "risk_class",
                "effect_class",
                "data_egress_class",
            },
        )
        self.assertEqual(created["availability"], "indeterminate")
        self.assertEqual(created["availability_reason"], "function_tool_run_review_required")
        self.assertEqual(self.client.get(f"{PATH}/{created['preset_id']}").json(), created)
        self.assertEqual(self.client.get(PATH).json()["presets"], [created])
        options = self.options(created)
        changed = self.client.put(
            f"{PATH}/{created['preset_id']}",
            json={
                **self.fixture.body(),
                "display_name": "Explicitly cleared",
                "expected_revision": created["revision"],
                "tool_options_snapshot_id": options["tool_options_snapshot_id"],
                "tool_binding_ids": [],
            },
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        replaced = changed.json()["preset"]
        self.assertEqual(replaced["function_tool_bindings"], [])
        self.assertNotEqual(
            replaced["function_tool_binding_set_digest"],
            created["function_tool_binding_set_digest"],
        )
        asyncio.run(self.fixture.mounted.stop())
        self.assertEqual(self.client.get(f"{PATH}/{created['preset_id']}").json(), replaced)
        deleted = self.client.request(
            "DELETE",
            f"{PATH}/{created['preset_id']}",
            json={"expected_revision": replaced["revision"]},
        )
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["preset"]["status"], "deleted")
        self.assertEqual(self.client.get(PATH).json()["presets"], [])
        self.assertEqual(len(self.fixture.events()), len(self.fixture.before) + 3)
        self.assertFalse(self.fixture.computer_calls.exists())

    def test_contextual_selection_requires_matching_snapshot_and_explicit_replacement(self):
        text_options = self.options()
        contextual_body = self.fixture.body() | {
            "execution_profile": CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            "tool_options_snapshot_id": text_options["tool_options_snapshot_id"],
            "tool_binding_ids": [text_options["options"][0]["binding_id"]],
        }
        for ids in (contextual_body["tool_binding_ids"], []):
            response = self.client.post(PATH, json=contextual_body | {"tool_binding_ids": ids})
            self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.fixture.events(), self.fixture.before)
        contextual = self.options(execution_profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE)
        self.assertEqual(contextual["model_contract_id"], "model.infer.contextual_tools.v1")
        response = self.client.post(
            PATH,
            json=contextual_body
            | {
                "tool_options_snapshot_id": contextual["tool_options_snapshot_id"],
                "tool_binding_ids": [contextual["options"][0]["binding_id"]],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        created = response.json()["preset"]
        self.assertEqual(created["execution_profile"], CONTEXTUAL_FUNCTION_TOOLS_PROFILE)
        self.assertEqual(self.client.get(f"{PATH}/{created['preset_id']}").json(), created)
        self.assertEqual(
            self.fixture.events()[-1].payload["execution_profile"],
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        )

        # Changing modes is a complete replacement. The old revision's
        # contextual snapshot cannot authorize text selection, even when empty.
        stale_mode = self.options(created, execution_profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE)
        replacement = self.fixture.body() | {
            "expected_revision": created["revision"],
            "tool_options_snapshot_id": stale_mode["tool_options_snapshot_id"],
            "tool_binding_ids": [],
        }
        response = self.client.put(f"{PATH}/{created['preset_id']}", json=replacement)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.client.get(f"{PATH}/{created['preset_id']}").json(), created)
        fresh_mode = self.options(created)
        response = self.client.put(
            f"{PATH}/{created['preset_id']}",
            json=replacement | {"tool_options_snapshot_id": fresh_mode["tool_options_snapshot_id"]},
        )
        self.assertEqual(response.status_code, 200, response.text)
        replaced = response.json()["preset"]
        self.assertEqual(replaced["execution_profile"], FUNCTION_TOOLS_PROFILE)
        self.assertEqual(replaced["function_tool_bindings"], [])
        self.assertNotEqual(replaced["revision"], created["revision"])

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

    def test_authority_precedes_body_query_identity_and_endpoint_work(self):
        denied = TestClient(
            create_asgi_app(
                services=replace(
                    self.services,
                    local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=False),
                )
            )
        )
        self.addCleanup(denied.close)
        cases = (
            ("GET", OPTIONS + "?unknown=private-sentinel"),
            ("GET", PATH),
            ("GET", PATH + "/invalid"),
            ("GET", PATH + "/invalid/tool-leaf-dependents?scope=private-sentinel"),
            ("GET", PATH + "/invalid/grant-requirements?scope=private-sentinel"),
            ("GET", PATH + "/invalid/access-status?scope=private-sentinel"),
            ("POST", PATH + "/invalid/grant-requirements/authorize-all"),
            ("POST", PATH + "/invalid/grant-requirements/invalid/revoke"),
            ("POST", PATH),
            ("PUT", PATH + "/invalid"),
            ("DELETE", PATH + "/invalid"),
        )
        for method, path in cases:
            with (
                self.subTest(method=method),
                patch(
                    "branespace.surfaces.http.features.agents.sequential_presets.function_tool_routes.parse_bounded_json_body"
                ) as parser,
            ):
                response = denied.request(
                    method, path, content="{private-sentinel", headers=AUTHORIZATION
                )
                self.assertEqual(response.status_code, 401, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private-sentinel", response.text)
                parser.assert_not_called()
        self.assertEqual(self.endpoint.calls, [])
        duplicate = self.client.get(
            PATH, headers=[("Authorization", "Bearer one"), ("Authorization", "Bearer two")]
        )
        self.assertEqual(duplicate.status_code, 401)

    def test_closed_strict_bounded_requests_reject_before_commands(self):
        for invalid in (
            body() | {"computer_selection_id": "sha256:" + "a" * 64},
            body() | {"function_tool_bindings": []},
            body() | {"command_origin": "local.cli"},
            body() | {"private-sentinel": "private-sentinel"},
            body() | {"tool_binding_ids": [OPAQUE, OPAQUE]},
            body() | {"tool_binding_ids": [OPAQUE] * 33},
            body() | {"tool_binding_ids": OPAQUE},
            body() | {"model_id": 123},
            body() | {"execution_profile": "agent.run.sequential.trusted_host.v1"},
            body() | {"execution_profile": None},
            {key: value for key, value in body().items() if key != "execution_profile"},
        ):
            response = self.client.post(PATH, json=invalid)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertNotIn("private-sentinel", response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
        duplicate = self.client.post(
            PATH, content=json.dumps(body())[:-1] + ',"tool_binding_ids":[]}'
        )
        self.assertEqual(duplicate.status_code, 400)
        oversized = self.client.post(PATH, content="x" * 16_385)
        self.assertEqual(oversized.status_code, 413)
        self.assertEqual(self.endpoint.calls, [])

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

    def test_routes_are_additive_and_publish_closed_selection_schema(self):
        schema = self.client.get("/openapi.json").json()
        self.assertEqual(set(schema["paths"][PATH]), {"get", "post"})
        self.assertEqual(set(schema["paths"][PATH + "/{preset_id}"]), {"get", "put", "delete"})
        self.assertEqual(set(schema["paths"][PATH + "/{preset_id}/access-status"]), {"get"})
        self.assertNotIn(PATH + "/default", schema["paths"])
        declared = FunctionToolPresetCreateRequest.model_json_schema()
        self.assertFalse(declared["additionalProperties"])
        self.assertIn("tool_binding_ids", declared["required"])
        self.assertIn("execution_profile", declared["required"])
        self.assertNotIn("function_tool_bindings", declared["properties"])


class _RecordingEndpoint:
    def __init__(self):
        self.calls = []
        self.error = RuntimeError("must not reach endpoint")

    def __getattr__(self, name):
        def call(**values):
            self.calls.append((name, values))
            raise self.error

        return call


class FunctionToolHttpShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_server_composes_one_catalog_with_the_mounted_host_and_shutdown_owner(self):
        with TemporaryDirectory() as temporary:
            home = ensure_home(Path(temporary) / "home")
            initialize_selected_core(home)
            app = create_server_app(
                app_home=home,
                local_shell_authority_handoff_shell_url="http://127.0.0.1:18873/",
            )
            endpoint = app.state.services.function_tool_preset_endpoint
            lifespan = app.state.services.lifespan_startup_service
            try:
                self.assertIs(type(endpoint), AppFunctionToolPresetEndpoint)
                self.assertIs(endpoint._service._mounted, app.state.plugin_runtime)
                remote = app.state.services.remote_tool_endpoint
                self.assertIs(remote, endpoint.remote_tools)
                self.assertIs(remote.catalog, endpoint._service._catalog._remote_catalog)
                self.assertIs(remote.catalog._mounted, app.state.plugin_runtime)
                self.assertIs(endpoint.grants._service._catalog, remote.catalog)
                self.assertIs(
                    endpoint.grants._service._presenters, lifespan._web_shell_presenter_registry
                )
                self.assertEqual(endpoint.grants._service._origin, "http://127.0.0.1:18873")
                self.assertIs(lifespan._function_tool_presets_close.__self__, endpoint)
                readers = app.state.services
                self.assertIs(
                    type(readers.function_tool_inspection_endpoint),
                    AppFunctionToolInspectionEndpoint,
                )
                self.assertEqual(
                    readers.function_tool_inspection_endpoint._home, endpoint._service._home
                )
                self.assertIs(
                    readers.agent_run_model_authority_endpoint._runtime_snapshot,
                    app.state.plugin_runtime,
                )
                self.assertIs(
                    readers.agent_run_composition_preset_endpoint._runtime_snapshot,
                    app.state.plugin_runtime,
                )
            finally:
                await lifespan.stop()
            self.assertTrue(endpoint.grants._service._stopping.is_set())
            self.assertTrue(endpoint._service._catalog._closed)
            self.assertTrue(remote.catalog._closed.is_set())
            self.assertTrue(remote._authority._closed)

    async def test_catalog_close_is_retryable_and_precedes_runtime_teardown(self):
        events = []

        def close():
            events.append("tools.close")
            if events.count("tools.close") == 1:
                raise RuntimeError("fixture catalog close failure")

        lifespan = AppServerLifespan(
            mounted_runtime=lifespan_fixture._LifecycleRuntime(events),
            memory_wake_worker=None,
            computer_executions=lifespan_fixture._LifecycleComputerExecution(events),
            function_tool_presets_close=close,
        )
        await lifespan.start()
        with self.assertRaisesRegex(RuntimeError, "fixture catalog close failure"):
            await lifespan.stop()
        self.assertNotIn("runtime.stop", events)
        await lifespan.stop()
        await lifespan.stop()
        self.assertEqual(events.count("tools.close"), 2)
        self.assertEqual(events.count("runtime.stop"), 1)
        self.assertLess(events.index("tools.close"), events.index("runtime.stop"))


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

    def test_public_review_preserves_supported_model_scopes_and_rejects_invalid_roles(self):
        projection = self.endpoint.inspect_grant_requirements(
            authority_scope=self.scope,
            shell_origin=self.origin,
            presenter_session_id=self.headers["Branespace-Presenter-Session-Id"],
            preset_id=self.f.profile.record.preset_id,
            **self.query,
        )
        events = self.f.harness.events.list_events()
        model, *remaining = projection.requirements
        for scope in (
            "model.infer.tools.authority_scope.v1",
            "model.infer.contextual_tools.authority_scope.v1",
            "model.infer.contextual_tools.authority_scope.v2",
            "model.infer.contextual_tools.authority_scope.v3",
        ):
            with self.subTest(scope=scope):
                requirement = replace(
                    model, grant=replace(model.grant, authority_scope_schema_id=scope)
                )
                public = replace(projection, requirements=(requirement, *remaining))
                with patch.object(self.endpoint, "inspect_grant_requirements", return_value=public):
                    response = self.client.get(self.path, params=self.query)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(
                    response.json()["requirements"][0]["grant"]["authority_scope_schema_id"],
                    scope,
                )
        for scope, role in (
            ("model.infer.contextual_tools.authority_scope.v999", "model_tools"),
            ("model.infer.contextual_tools.authority_scope.v2", "conversation_context"),
        ):
            with self.subTest(scope=scope, role=role):
                invalid = replace(
                    model, role=role, grant=replace(model.grant, authority_scope_schema_id=scope)
                )
                public = replace(projection, requirements=(invalid, *remaining))
                with patch.object(self.endpoint, "inspect_grant_requirements", return_value=public):
                    response = self.client.get(self.path, params=self.query)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertNotIn(scope, response.text)
        self.assertEqual(self.f.harness.events.list_events(), events)
        self.assertEqual(self.f.harness.requests(), [])
        self.assertFalse(self.f.harness.computer_calls.exists())

    def test_public_review_includes_compaction_without_relaxing_exact_grant_validation(self):
        projection = self.endpoint.inspect_grant_requirements(
            authority_scope=self.scope,
            shell_origin=self.origin,
            presenter_session_id=self.headers["Branespace-Presenter-Session-Id"],
            preset_id=self.f.profile.record.preset_id,
            **self.query,
        )
        events = self.f.harness.events.list_events()
        model, context, *tools = projection.requirements
        retention = replace(
            model,
            requirement_id=str(uuid4()),
            role="context_compaction",
            grant=replace(
                model.grant,
                capability_name="context.compact",
                risk_class="high",
                authority_scope_schema_id="context.compact.authority_scope.v1",
                authority_scope_digest="sha256:" + "c" * 64,
            ),
            destination="fixture.compaction.provider",
            effect_class="private_context_retention",
            data_egress_class="none",
        )
        summary = replace(
            model,
            requirement_id=str(uuid4()),
            role="compaction_summary",
            grant=replace(
                model.grant,
                caller_plugin_id="fixture.compaction",
                risk_class="high",
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope_digest="sha256:" + "d" * 64,
            ),
        )

        def read(requirements):
            public = replace(projection, requirements=tuple(requirements))
            with patch.object(self.endpoint, "inspect_grant_requirements", return_value=public):
                return self.client.get(self.path, params=self.query)

        valid = [model, context, retention, summary, *tools]
        response = read(valid)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        requirements = response.json()["requirements"]
        self.assertEqual(
            [item["role"] for item in requirements[:4]],
            ["model_tools", "conversation_context", "context_compaction", "compaction_summary"],
        )
        self.assertEqual(requirements[2]["grant"]["caller_plugin_id"], model.grant.caller_plugin_id)
        self.assertEqual(requirements[3]["grant"]["caller_plugin_id"], "fixture.compaction")

        invalid_pairs = {
            "retention only": [retention],
            "summary only": [summary],
            "reversed pair": [summary, retention],
            "duplicate retention": [retention, retention, summary],
            "retention scope": [replace(retention, grant=summary.grant), summary],
            "summary scope": [retention, replace(summary, grant=retention.grant)],
            "retention caller": [
                replace(
                    retention, grant=replace(retention.grant, caller_plugin_id="foreign.caller")
                ),
                summary,
            ],
            "retention risk": [
                replace(retention, grant=replace(retention.grant, risk_class="low")),
                summary,
            ],
            "retention egress": [
                replace(retention, data_egress_class="external_provider"),
                summary,
            ],
            "retention tool": [replace(retention, tool_binding_id=str(uuid4())), summary],
            "summary destination": [retention, replace(summary, destination="other.model")],
            "summary egress": [retention, replace(summary, data_egress_class="other")],
            "summary effect": [
                retention,
                replace(summary, effect_class="private_context_retention"),
            ],
            "summary approval": [
                retention,
                replace(summary, operation_approval_class="per_operation"),
            ],
        }
        for name, pair in invalid_pairs.items():
            with self.subTest(name=name):
                response = read([model, context, *pair, *tools])
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(
                    response.json(), {"detail": "Function tool grant review is unavailable."}
                )
        with self.subTest(name="compaction after tool inventory"):
            self.assertEqual(read([model, context, *tools, retention, summary]).status_code, 503)

        # A full inventory retains its 32 tool pairs and both native/Memory pairs
        # when compaction contributes two additional independently scoped grants.
        pairs = []
        for _ in range(33):
            binding = str(uuid4())
            pairs.extend(
                replace(item, requirement_id=str(uuid4()), tool_binding_id=binding)
                for item in tools[:2]
            )
        children = []
        for role, capability, scope in (
            ("native_image_generation", "image.generate", "image.generate.authority_scope.v2"),
            ("native_web_search", "web.search", "web.search.authority_scope.v1"),
            ("memory_retention", "model.infer", "model.infer.authority_scope.v1"),
            ("memory_embedding", "model.embed", "model.embed.authority_scope.v1"),
        ):
            children.append(
                replace(
                    model,
                    requirement_id=str(uuid4()),
                    role=role,
                    grant=replace(
                        model.grant,
                        capability_name=capability,
                        authority_scope_schema_id=scope,
                        risk_class="high",
                        caller_plugin_id="fixture.memory"
                        if role.startswith("memory_")
                        else model.grant.caller_plugin_id,
                    ),
                    effect_class=role.removeprefix("native_"),
                )
            )
        complete = [model, context, retention, summary, *pairs[:64], *children]
        self.assertEqual(len(complete), 72)
        self.assertEqual(read(complete).status_code, 200)
        self.assertEqual(read([*complete[:68], *pairs[64:], *children]).status_code, 503)
        self.assertEqual(self.f.harness.events.list_events(), events)
        self.assertEqual(self.f.harness.requests(), [])
        self.assertFalse(self.f.harness.computer_calls.exists())

    def test_public_review_authorize_and_revoke_use_only_captured_selectors(self):
        events = self.f.harness.events.list_events()
        status_path = self.path.removesuffix("grant-requirements") + "access-status"

        def check_status(pending):
            before = self.f.harness.events.list_events()
            response = self.client.get(status_path, params=self.query)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(
                response.json(),
                {
                    "preset_id": self.f.profile.record.preset_id,
                    "preset_revision": self.query["expected_revision"],
                    "presenter_session_id": self.headers["Branespace-Presenter-Session-Id"],
                    "computer_allowance": 1,
                    "delegation_lifetime_seconds": 600,
                    "pending_permissions": pending,
                },
            )
            self.assertEqual(self.f.harness.events.list_events(), before)

        with patch("socket.getaddrinfo", side_effect=AssertionError("Grant HTTP performed DNS")):
            with patch.object(
                self.endpoint.permission_owner,
                "inspect",
                side_effect=AssertionError("Status created an actionable review"),
            ):
                check_status(6)
            response = self.client.get(self.path, params=self.query)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            review = response.json()
            self.assertEqual(
                review["presenter_session_id"], self.headers["Branespace-Presenter-Session-Id"]
            )
            self.assertEqual(review["computer_allowance"], 1)
            self.assertEqual(review["predicate_count"], 1)
            self.assertEqual(
                [item["role"] for item in review["requirements"]],
                [
                    "model_tools",
                    "conversation_context",
                    "agent_use",
                    "leaf_effect",
                    "agent_use",
                    "leaf_effect",
                ],
            )
            self.assertTrue(
                all(item["grant_status"] == "missing" for item in review["requirements"])
            )
            self.assertEqual(self.f.harness.events.list_events(), events)
            for changes in (
                {"computer_allowance": "01"},
                {"computer_allowance": "true"},
                {"computer_allowance": 0},
                {"delegation_lifetime_seconds": 0},
                {"scope": "private-sentinel"},
            ):
                refused = self.client.get(self.path, params=self.query | changes)
                self.assertEqual(refused.status_code, 422, refused.text)
                self.assertNotIn("private-sentinel", refused.text)
            duplicate = self.client.get(
                self.path, params=list(self.query.items()) + [("computer_allowance", 2)]
            )
            self.assertEqual(duplicate.status_code, 422)
            with_body = self.client.request("GET", self.path, params=self.query, content="{}")
            self.assertEqual(with_body.status_code, 422)
            command = dict(
                grant_requirements_snapshot_id=review["grant_requirements_snapshot_id"],
                expected_preset_revision=review["preset_revision"],
                idempotency_key=str(uuid4()),
            )
            injected = self.client.post(
                self.path + "/authorize-all", json=command | {"risk_class": "low"}
            )
            self.assertEqual(injected.status_code, 422)
            foreign = self.client.post(
                self.path + "/authorize-all",
                json=command | {"grant_requirements_snapshot_id": str(uuid4())},
            )
            self.assertEqual(foreign.status_code, 503)
            self.assertEqual(self.f.harness.events.list_events(), events)
            granted = self.client.post(self.path + "/authorize-all", json=command)
            self.assertEqual(granted.status_code, 200, granted.text)
            self.assertFalse(granted.json()["duplicate"])
            check_status(0)
            events = self.f.harness.events.list_events()
            replay = self.client.post(self.path + "/authorize-all", json=command)
            self.assertEqual(replay.status_code, 200, replay.text)
            self.assertTrue(replay.json()["duplicate"])
            self.assertEqual(self.f.harness.events.list_events(), events)
            current = self.client.get(self.path, params=self.query).json()
            leaf = next(item for item in current["requirements"] if item["role"] == "leaf_effect")
            revoked = self.client.post(
                self.path + "/" + leaf["requirement_id"] + "/revoke",
                json=dict(
                    expected_preset_revision=current["preset_revision"],
                    expected_grant_revision=leaf["grant_revision"],
                    idempotency_key=str(uuid4()),
                ),
            )
            self.assertEqual(revoked.status_code, 200, revoked.text)
            self.assertEqual(revoked.json()["operation"], "revoke")
            self.assertFalse(revoked.json()["duplicate"])
            check_status(1)
        self.assertEqual(self.f.harness.requests(), [])
        self.assertFalse(self.f.harness.computer_calls.exists())
