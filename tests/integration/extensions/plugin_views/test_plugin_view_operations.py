from __future__ import annotations

import asyncio
import inspect
import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.features.extensions.plugin_views.composition import AppPluginViewEndpoint
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.contract.extensions.catalogs.manifests.test_plugin_view_types_manifest import (
    manifest_data,
)
from tests.integration.extensions.plugin_views.test_http_plugin_views import (
    AUTHORIZATION,
    _route_app,
)
from tests.integration.extensions.plugin_views.test_plugin_view_catalog import _activate
from tests.support.plugins.lifecycle import initialized_home


class PluginViewOperationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = initialized_home(self.root)
        self.sources = self.root / "plugins"
        for plugin_id, capability, bridge_version in (
            ("example.calendar", "calendar.shift", 2),
            ("example.game", "game.move", 3),
            ("example.workspace", "workspace.change", 5),
        ):
            _write_operation_plugin(
                self.sources, plugin_id, capability, bridge_version=bridge_version
            )
            result = _activate(self.home, self.sources, plugin_id=plugin_id)
            self.assertTrue(result.activated, result.failure_detail)
        self.runtime = load_and_mount_plugin_runtime(
            home=self.home, plugin_source_roots=(self.sources,)
        )
        asyncio.run(self.runtime.start())
        self.addCleanup(lambda: asyncio.run(self.runtime.stop()))
        self.storage_provider = self.enterContext(
            select_core_storage(self.home)
        ).conversation_storage()
        self.endpoint = AppPluginViewEndpoint(
            app_home=self.home,
            plugin_source_roots=(self.sources,),
            mounted_runtime=self.runtime,
            storage_provider=self.storage_provider,
        )
        self.client = TestClient(_route_app(self.endpoint))
        self.addCleanup(self.client.close)
        self.views = self.client.get("/api/v1/plugin-view-types", headers=AUTHORIZATION).json()[
            "view_types"
        ]

    def request(self, index=0, **overrides):
        view = self.views[index]
        return (
            {
                key: view[key]
                for key in (
                    "declaring_plugin_id",
                    "plugin_version",
                    "view_type_id",
                    "declaration_digest",
                    "manifest_digest",
                    "activation_lifecycle_revision",
                    "runtime_artifact_revision",
                )
            }
            | {"operation_id": "apply", "action_id": str(uuid4()), "payload": {"value": 2}}
            | overrides
        )

    def invoke(self, body, **options):
        response = self.client.post(
            "/api/v1/plugin-view-operations/invoke", headers=AUTHORIZATION, json=body, **options
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def calls(self):
        return sum(
            len(inspect.unwrap(handler.handler).__globals__["calls"])
            for handler in self.runtime.loading_result.provider_handlers
        )

    def test_unrelated_v2_v3_v5_plugins_invoke_only_their_own_exact_contracts(self):
        self.assertEqual([view["bridge_version"] for view in self.views], [2, 3, 5])
        for index in (0, 1, 2):
            with self.subTest(index=index):
                request = self.request(index)
                self.assertEqual(
                    self.invoke(request),
                    {"outcome": "completed", "result": {"value": 3}},
                )
                if index == 0:
                    with self.subTest(replay=True):
                        self.assertEqual(self.invoke(request), {"outcome": "outcome_unknown"})
                        self.assertEqual(self.calls(), 1)
        self.assertEqual(self.calls(), 3)

    def test_invalid_undeclared_foreign_or_stale_requests_never_enter_handlers(self):
        for index in (0, 1, 2):
            for overrides in (
                {"operation_id": "undeclared"},
                {"payload": {"value": "private-sentinel"}},
                {"payload": {"value": 2, "caller_plugin_id": "example.game"}},
                {"manifest_digest": "sha256:" + "f" * 64},
                {"declaring_plugin_id": "example.foreign"},
            ):
                with self.subTest(index=index, overrides=overrides):
                    self.assertEqual(
                        self.invoke(self.request(index, **overrides)), {"outcome": "refused"}
                    )
        self.assertEqual(self.calls(), 0)

    def test_response_schema_failure_and_provider_exception_preserve_unknown_without_replay(self):
        from branespace.data_layer.sqlite.operational_failures.store import (
            SQLiteOperationalFailureStore,
        )

        for value in (13, 14):
            request = self.request(payload={"value": value})
            self.assertEqual(self.invoke(request), {"outcome": "outcome_unknown"})
            self.assertEqual(self.invoke(request), {"outcome": "outcome_unknown"})
        self.assertEqual(self.calls(), 2)
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            active = SQLiteOperationalFailureStore(connection).list_active()
        self.assertEqual(len(active), 2)
        self.assertEqual({item.observation.outcome for item in active}, {"outcome_unknown"})
        self.assertIn("response_invalid", {item.diagnostic_code for item in active})
        self.assertNotIn("private-sentinel", repr(active))

    def test_disable_fences_dispatch(self):
        disable_plugin(
            home=self.home,
            plugin_id=self.views[0]["declaring_plugin_id"],
            plugin_source_roots=(self.sources,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertEqual(self.invoke(self.request()), {"outcome": "refused"})
        self.assertEqual(self.calls(), 0)

    def test_stopped_runtime_fences_dispatch(self):
        asyncio.run(self.runtime.stop())
        self.assertEqual(self.invoke(self.request()), {"outcome": "refused"})
        self.assertEqual(self.calls(), 0)

    def test_declared_high_risk_operation_cannot_grant_its_own_permission(self):
        plugin_id = "example.privileged"
        _write_operation_plugin(
            self.sources, plugin_id, "device.change", risk_class="high", bridge_version=3
        )
        activation = _activate(self.home, self.sources, plugin_id=plugin_id)
        self.assertTrue(activation.activated, activation.failure_detail)
        runtime = load_and_mount_plugin_runtime(home=self.home, plugin_source_roots=(self.sources,))
        asyncio.run(runtime.start())
        self.addCleanup(lambda: asyncio.run(runtime.stop()))
        endpoint = AppPluginViewEndpoint(
            app_home=self.home,
            plugin_source_roots=(self.sources,),
            mounted_runtime=runtime,
            storage_provider=self.storage_provider,
        )
        view = next(
            view
            for view in endpoint.list_view_types().view_types
            if view["declaring_plugin_id"] == plugin_id
        )
        coordinate = {key: view[key] for key in self.request() if key in view}
        result = endpoint.invoke_operation(
            coordinate=coordinate,
            operation_id="apply",
            payload={"value": 2},
            authority_scope="test",
            action_id=str(uuid4()),
        )
        self.assertEqual(result, {"outcome": "refused"})
        self.assertFalse(
            any(
                inspect.unwrap(handler.handler).__globals__["calls"]
                for handler in runtime.loading_result.provider_handlers
            )
        )

    def test_release_revoked_after_effect_withholds_result_and_preserves_uncertainty(self):
        provider = self.runtime.loading_result.provider_handlers[0]
        plugin_id = provider.provider_plugin_id
        inspect.unwrap(provider.handler).__globals__["after_effect"] = lambda: disable_plugin(
            home=self.home,
            plugin_id=plugin_id,
            plugin_source_roots=(self.sources,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        index = next(
            index
            for index, view in enumerate(self.views)
            if view["declaring_plugin_id"] == plugin_id
        )
        self.assertEqual(self.invoke(self.request(index)), {"outcome": "outcome_unknown"})
        self.assertEqual(self.calls(), 1)

    def test_authority_and_closed_http_body_precede_dispatch(self):
        response = TestClient(_route_app(self.endpoint, allowed=False)).post(
            "/api/v1/plugin-view-operations/invoke",
            headers=AUTHORIZATION,
            content='{"private-sentinel":',
        )
        self.assertEqual(response.status_code, 401)
        for body in (
            self.request(caller_plugin_id="example.game"),
            self.request(payload={"value": "x" * 90_000}),
        ):
            response = self.client.post(
                "/api/v1/plugin-view-operations/invoke", headers=AUTHORIZATION, json=body
            )
            self.assertIn(response.status_code, (413, 422))
            self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(self.calls(), 0)


def _write_operation_plugin(
    source_root: Path, plugin_id: str, capability: str, risk_class="low", *, bridge_version=2
):
    plugin = source_root / plugin_id
    plugin.mkdir(parents=True)
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["value"],
        "properties": {"value": {"type": "integer", "minimum": 0, "maximum": 100}},
    }
    package = {
        "contract_id": capability + ".v1",
        "capability_name": capability,
        "semantic_profile": {
            "profile_id": capability + ".semantics.v1",
            "media_type": "text/markdown;charset=utf-8",
            "document": "Increment a local test counter once and return the next value.",
        },
        "request_schema": {
            "schema_id": capability + ".request.v1",
            "schema_language": "branespace.closed_json_schema.v1",
            "schema": schema,
        },
        "response_schema": {
            "schema_id": capability + ".response.v1",
            "schema_language": "branespace.closed_json_schema.v1",
            "schema": schema,
        },
    }
    parsed = parse_capability_contract_packages([package])[0]
    reference = {
        "steward_plugin_id": plugin_id,
        "contract_id": package["contract_id"],
        "contract_digest": capability_contract_digest(steward_plugin_id=plugin_id, package=parsed),
    }
    provider_id = plugin_id + ".operation"
    manifest = {
        "id": plugin_id,
        "name": plugin_id,
        "version": "1.0.0",
        "type": "feature",
        "entrypoints": {"python": "plugin_runtime:register"},
        "runtime_artifacts": ["plugin_runtime.py", "view.js"],
        "capabilities": {
            "provides": [
                {"name": capability, "risk_class": risk_class, "contract_references": [reference]}
            ],
            "requires": [capability],
            "contracts": [package],
            "contract_requirements": [{"name": capability, "accepts": [reference]}],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "view_types": [
            {
                "view_type_id": "manager.v2",
                "title": "Manager",
                "description": "Own operations",
                "script_path": "view.js",
                "record_access": [],
                "bridge_version": 2,
                "placement": "system.module",
                "operation_access": [
                    {
                        "operation_id": "apply",
                        "provider_id": provider_id,
                        "capability_name": capability,
                        "contract_reference": reference,
                    }
                ],
            }
        ],
    }
    if bridge_version == 3:
        record_manifest = json.loads(
            json.dumps(manifest_data()).replace("fixture.entry", plugin_id + ".entry")
        )
        for field in ("brane_types", "relation_types", "event_types", "domain_record_types"):
            manifest[field] = record_manifest[field]
        manifest["view_types"][0].update(
            view_type_id="manager.v3",
            bridge_version=3,
            placement="contextual",
            subject_access=[{"kind": "domain_record", "record_type_id": plugin_id + ".entry.v1"}],
            record_access=[{"record_type_id": plugin_id + ".entry.v1", "operations": ["read"]}],
        )
    elif bridge_version == 5:
        manifest["view_types"][0].update(bridge_version=5, placement="workspace")
    (plugin / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (plugin / "view.js").write_text("globalThis.fixture = true;", encoding="utf-8")
    (plugin / "plugin_runtime.py").write_text(
        f"""calls = []
after_effect = None
def operation(request):
    calls.append(request.payload)
    if after_effect is not None: after_effect()
    value = request.payload["value"]
    if value == 13: raise RuntimeError("private-sentinel")
    if value == 14: return {{"invalid": "private-sentinel"}}
    return {{"value": value + 1}}
def register(context):
    context.provide_capability(
        provider_id={provider_id!r}, capability_name={capability!r},
        risk_class={risk_class!r}, handler=operation)
    context.declare_provider_contract(provider_id={provider_id!r}, **{reference!r})
""",
        encoding="utf-8",
    )
