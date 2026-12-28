from __future__ import annotations

import json
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    activate_capability_fixtures,
    activate_probe,
    event_ids,
    grant_and_revoke_permission_gate,
    high_risk_inputs,
    initialized_permission_gate_home,
)
from tests.support.http.local_server import (
    LocalHttpTestCase,
    create_permission_inspection_app,
    create_server_app_with_local_secret,
)
from tests.support.plugins.lifecycle import write_manifest
from tests.support.substrate.home import initialized_home, pinned_sqlite_provider

SNAPSHOT_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.snapshot_provider"
SNAPSHOT_PROVIDER_ID = "ai.branespace.fixture.snapshot_provider.default"
SNAPSHOT_CALLER_PLUGIN_ID = "ai.branespace.fixture.snapshot_caller"
SNAPSHOT_CAPABILITY_NAME = "fixture.snapshot.observe"


PREFLIGHT = "/api/v1/capability-invocations/preflight"
PROBE = {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": CAPABILITY_NAME}
GATE = {
    "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
    "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
    "provider_id": PERMISSION_GATE_PROVIDER_ID,
}


def _mounted_client(home, source_root=PLUGIN_SOURCE_ROOT):
    return TestClient(create_server_app(app_home=home, plugin_source_roots=(source_root,)))


class HttpCapabilityInvocationPreflightSurfaceTests(LocalHttpTestCase):
    def test_server_runtime_diagnostic_gets_reuse_mounted_runtime_snapshot(self) -> None:
        root = self.new_root()
        app_home = initialized_home(root)
        plugin_source_root = root / "plugins"
        counter_path = root / "runtime-entrypoint-count.txt"
        provider_manifest_path = write_counted_snapshot_runtime_fixtures(
            plugin_source_root,
            counter_path=counter_path,
        )
        activate_capability_fixtures(
            app_home, plugin_source_root, (SNAPSHOT_PROVIDER_PLUGIN_ID, SNAPSHOT_CALLER_PLUGIN_ID)
        )

        app = create_server_app_with_local_secret(
            app_home=app_home, plugin_source_roots=(plugin_source_root,)
        )

        self.assertEqual(counter_path.read_text(encoding="utf-8"), "1")
        with TestClient(app) as client:
            for _ in range(2):
                assert_snapshot_runtime_diagnostics_ready(self, client)
            self.assertEqual(counter_path.read_text(encoding="utf-8"), "1")

            manifest = json.loads(provider_manifest_path.read_text(encoding="utf-8"))
            manifest["version"] = "0.2.0"
            provider_manifest_path.write_text(
                json.dumps(manifest, indent=2) + "\n",
                encoding="utf-8",
            )

            assert_snapshot_runtime_diagnostics_ready(self, client)

        self.assertEqual(counter_path.read_text(encoding="utf-8"), "1")

    def test_preflight_endpoint_reports_missing_database_without_creating_it(
        self,
    ) -> None:
        app_home = self.new_root() / ".branespace"
        app = create_permission_inspection_app(
            app_home=app_home, plugin_source_roots=(PLUGIN_SOURCE_ROOT,)
        )
        self._assert_missing(app_home, self.client(app).get(PREFLIGHT, params=PROBE))

    def test_preflight_recovers_on_the_same_provider_after_losing_the_home(self) -> None:
        root = self.new_root()
        app_home = activate_probe(initialized_home(root))
        app = create_permission_inspection_app(
            app_home=app_home,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            storage_provider=pinned_sqlite_provider(app_home),
        )
        client = self.client(app)
        before = event_ids(app_home)
        online = client.get(PREFLIGHT, params=PROBE)
        self.assertEqual(online.status_code, 200)
        self.assertEqual(online.json()["preflight_state"], "ready")
        offline = app_home.rename(root / "offline")
        try:
            self._assert_missing(app_home, client.get(PREFLIGHT, params=PROBE))
        finally:
            offline.rename(app_home)
        restored = client.get(PREFLIGHT, params=PROBE)
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json(), online.json())
        self.assertEqual(event_ids(app_home), before)

    def _assert_missing(self, app_home, response):
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["app_home"], str(app_home.resolve()))
        self.assertEqual(body["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertTrue(body["command_allowed"])
        self.assertEqual(body["preflight_state"], "unavailable")
        self.assertEqual(body["admission_state"], "unavailable")
        self.assertEqual(body["database_error"], "Selected runtime storage facts are unavailable.")
        self.assertEqual(body["providers"], [])
        self.assertFalse(database_path(app_home).exists())
        self.assertFalse(app_home.exists())

    def _high_risk_preflight(self, provider_id):
        inputs = high_risk_inputs(initialized_home(self.new_root()))
        with _mounted_client(inputs["home"], inputs["plugin_source_roots"][0]) as client:
            return client.get(
                PREFLIGHT,
                params={
                    "caller_plugin_id": HIGH_CALLER_PLUGIN_ID,
                    "capability_name": HIGH_CAPABILITY_NAME,
                    "provider_id": provider_id,
                },
            )

    def test_preflight_endpoint_reports_not_routed_for_unknown_provider(self) -> None:
        response = self._high_risk_preflight("ai.branespace.fixture.missing.default")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["preflight_state"], "not_routed")
        self.assertEqual(body["admission_state"], "not_routed")
        self.assertEqual(body["route_state"], "invalid_provider")
        self.assertIsNone(body["selected_provider_id"])
        self.assertIsNone(body["permission_allowed"])

    def test_preflight_endpoint_reports_permission_gate_denied_after_revoked_grant(
        self,
    ) -> None:
        app_home = initialized_permission_gate_home(self.new_root())
        grant_and_revoke_permission_gate(app_home)

        with _mounted_client(app_home) as client:
            response = client.get(PREFLIGHT, params=GATE)
        self._assert_gate_denied(response)

    def _assert_gate_denied(self, response):
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["preflight_state"], "admission_denied")
        self.assertEqual(body["preflight_reason"], HIGH_RISK_REASON)
        self.assertEqual(body["admission_state"], "denied")
        self.assertEqual(body["admission_reason"], HIGH_RISK_REASON)
        self.assertEqual(body["selected_provider_id"], PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(
            body["selected_provider_plugin_id"],
            PERMISSION_GATE_PROVIDER_PLUGIN_ID,
        )
        self.assertEqual(body["selected_capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(body["selected_risk_class"], "high")
        self.assertFalse(body["permission_allowed"])
        self.assertEqual(body["permission_reason"], HIGH_RISK_REASON)
        self.assertFalse(body["handler_ready"])


def write_counted_snapshot_runtime_fixtures(
    source_root: Path,
    *,
    counter_path: Path,
) -> Path:
    provider_module_name = SNAPSHOT_PROVIDER_PLUGIN_ID.rsplit(".", 1)[-1]
    provider_dir = source_root / provider_module_name
    write_manifest(
        provider_dir,
        plugin_id=SNAPSHOT_PROVIDER_PLUGIN_ID,
        entrypoint=f"{provider_module_name}:register",
        provides=[{"name": SNAPSHOT_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (provider_dir / f"{provider_module_name}.py").write_text(
        "\n".join(
            (
                "from pathlib import Path",
                "",
                f"COUNTER_PATH = Path({str(counter_path)!r})",
                "",
                "",
                "def handle(payload):",
                "    return {'observed': True}",
                "",
                "",
                "def register(context):",
                "    count = int(COUNTER_PATH.read_text()) if COUNTER_PATH.exists() else 0",
                "    COUNTER_PATH.write_text(str(count + 1))",
                "    context.provide_capability(",
                f"        provider_id={SNAPSHOT_PROVIDER_ID!r},",
                f"        capability_name={SNAPSHOT_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )

    caller_module_name = SNAPSHOT_CALLER_PLUGIN_ID.rsplit(".", 1)[-1]
    caller_dir = source_root / caller_module_name
    write_manifest(
        caller_dir,
        plugin_id=SNAPSHOT_CALLER_PLUGIN_ID,
        entrypoint=f"{caller_module_name}:register",
        provides=[],
        requires=[SNAPSHOT_CAPABILITY_NAME],
    )
    (caller_dir / f"{caller_module_name}.py").write_text(
        "def register(context):\n    return None\n",
        encoding="utf-8",
    )
    return provider_dir / "plugin.json"


def assert_snapshot_runtime_diagnostics_ready(
    test: unittest.TestCase,
    client: TestClient,
) -> None:
    preflight_requests = (
        (PREFLIGHT, {}),
        (
            "/api/v1/capability-invocations/local-http-preflight",
            {"Authorization": "Bearer local-secret"},
        ),
    )
    for path, headers in preflight_requests:
        response = client.get(
            path,
            headers=headers,
            params={
                "caller_plugin_id": SNAPSHOT_CALLER_PLUGIN_ID,
                "capability_name": SNAPSHOT_CAPABILITY_NAME,
            },
        )
        test.assertEqual(response.status_code, 200)
        test.assertEqual(response.json()["preflight_state"], "ready")
        test.assertEqual(response.json()["selected_provider_id"], SNAPSHOT_PROVIDER_ID)

    permission_decision = client.get(
        "/api/v1/permission-decisions/inspect",
        params={
            "caller_plugin_id": SNAPSHOT_CALLER_PLUGIN_ID,
            "capability_name": SNAPSHOT_CAPABILITY_NAME,
        },
    )
    test.assertEqual(permission_decision.status_code, 200)
    test.assertTrue(permission_decision.json()["decision_available"])
    test.assertTrue(permission_decision.json()["allowed"])
    test.assertEqual(permission_decision.json()["provider_id"], SNAPSHOT_PROVIDER_ID)

    promptability = client.get(
        "/api/v1/permission-promptability/system-gate",
        headers={"Authorization": "Bearer local-secret"},
    )
    test.assertEqual(promptability.status_code, 200)
    test.assertEqual(promptability.json()["source_surface"], "local_http")
