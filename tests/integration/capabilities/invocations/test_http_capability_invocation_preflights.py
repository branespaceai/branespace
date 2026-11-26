from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient  # noqa: F401

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.features.governance.capabilities.composition import (
    AppCapabilityInvocationPreflightReader,
)
from branespace.app.services.governance.permissions.commands import grant_permission
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    GRANT_MATCHED_REASON,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    HIGH_RISK_REASON,
    LOW_HANDLERLESS_CALLER_PLUGIN_ID,
    LOW_HANDLERLESS_CAPABILITY_NAME,
    LOW_HANDLERLESS_PROVIDER_ID,
    LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
    LOW_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RAISING_HANDLER_CALLER_PLUGIN_ID,
    RAISING_HANDLER_CAPABILITY_NAME,
    RAISING_HANDLER_PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    event_types,
    grant_and_revoke_permission_gate,
    write_caller_fixture,
    write_low_risk_handlerless_caller_fixture,
    write_low_risk_handlerless_provider_fixture,
    write_provider_fixture,
    write_raising_handler_caller_fixture,
    write_raising_handler_provider_fixture,
)
from tests.support.plugins.lifecycle import (
    install_enable_activate_plugin,
    write_manifest,
)
from tests.support.substrate.home import initialized_home

SNAPSHOT_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.snapshot_provider"
SNAPSHOT_PROVIDER_ID = "ai.branespace.fixture.snapshot_provider.default"
SNAPSHOT_CALLER_PLUGIN_ID = "ai.branespace.fixture.snapshot_caller"
SNAPSHOT_CAPABILITY_NAME = "fixture.snapshot.observe"


def event_ids(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.id for event in SQLiteEventStore(connection).list_events())


class HttpCapabilityInvocationPreflightSurfaceTests(unittest.TestCase):
    def test_app_server_reader_projects_ready_preflight_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = AppCapabilityInvocationPreflightReader(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                storage_provider=self.enterContext(
                    select_core_storage(app_home)
                ).conversation_storage(),
            ).inspect_preflight(
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
            )

        self.assertEqual(result.app_home, str(app_home))
        self.assertEqual(result.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertTrue(result.command_allowed)
        self.assertEqual(result.command_reason, "command origin allowed.")
        self.assertEqual(result.caller_plugin_id, CALLER_PLUGIN_ID)
        self.assertEqual(result.capability_name, CAPABILITY_NAME)
        self.assertIsNone(result.requested_provider_id)
        self.assertEqual(result.preflight_state, "ready")
        self.assertEqual(result.preflight_reason, LOW_RISK_REASON)
        self.assertEqual(result.admission_state, "admitted")
        self.assertEqual(result.route_state, "selected")
        self.assertEqual(result.selected_provider_id, PROVIDER_ID)
        self.assertEqual(result.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
        self.assertEqual(result.selected_capability_name, CAPABILITY_NAME)
        self.assertEqual(result.selected_risk_class, "low")
        self.assertTrue(result.permission_allowed)
        self.assertTrue(result.caller_active)
        self.assertTrue(result.caller_declares_capability)
        self.assertEqual(result.provider_handler_count, 1)
        self.assertTrue(result.selected_provider_handler_registered)
        self.assertTrue(result.handler_ready)
        self.assertEqual(len(result.providers), 1)
        provider = result.providers[0]
        self.assertEqual(provider.provider_id, PROVIDER_ID)
        self.assertEqual(provider.provider_plugin_id, PROVIDER_PLUGIN_ID)
        self.assertEqual(provider.capability_name, CAPABILITY_NAME)
        self.assertEqual(provider.risk_class, "low")
        self.assertTrue(provider.handler_registered)

    def test_preflight_endpoint_returns_ready_preflight_response(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "app_home": str(app_home),
                "command_name": "kernel.capability_invocations.invoke",
                "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
                "command_allowed": True,
                "command_reason": "command origin allowed.",
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
                "requested_provider_id": None,
                "preflight_state": "ready",
                "preflight_reason": LOW_RISK_REASON,
                "admission_state": "admitted",
                "admission_reason": LOW_RISK_REASON,
                "database_error": None,
                "grant_read_error": None,
                "runtime_lifecycle_error": None,
                "runtime_activation_error": None,
                "runtime_failed_import_count": 0,
                "runtime_failed_entrypoint_count": 0,
                "runtime_failed_provider_validation_count": 0,
                "source_error_count": 0,
                "source_conflict_count": 0,
                "route_state": "selected",
                "route_reason": "exactly one provider matched capability.",
                "provider_count": 1,
                "provider_omitted_count": 0,
                "selected_provider_id": PROVIDER_ID,
                "selected_provider_plugin_id": PROVIDER_PLUGIN_ID,
                "selected_capability_name": CAPABILITY_NAME,
                "selected_risk_class": "low",
                "permission_allowed": True,
                "permission_reason": LOW_RISK_REASON,
                "caller_active": True,
                "caller_declares_capability": True,
                "provider_handler_count": 1,
                "selected_provider_handler_registered": True,
                "handler_ready": True,
                "providers": [
                    {
                        "provider_id": PROVIDER_ID,
                        "provider_plugin_id": PROVIDER_PLUGIN_ID,
                        "capability_name": CAPABILITY_NAME,
                        "risk_class": "low",
                        "handler_registered": True,
                    }
                ],
            },
        )

    def test_server_runtime_diagnostic_gets_reuse_mounted_runtime_snapshot(self) -> None:
        from tests.support.http.local_server import (
            create_server_app_with_local_secret as create_server_app,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            counter_path = root / "runtime-entrypoint-count.txt"
            provider_manifest_path = write_counted_snapshot_runtime_fixtures(
                plugin_source_root,
                counter_path=counter_path,
            )
            install_enable_activate_plugin(
                app_home,
                SNAPSHOT_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                SNAPSHOT_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(plugin_source_root,),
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
        from tests.support.http.local_server import (
            create_permission_inspection_app as create_server_app,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["app_home"], str(app_home.resolve()))
            self.assertEqual(body["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
            self.assertTrue(body["command_allowed"])
            self.assertEqual(body["preflight_state"], "unavailable")
            self.assertEqual(body["admission_state"], "unavailable")
            self.assertEqual(
                body["database_error"], "Selected runtime storage facts are unavailable."
            )
            self.assertEqual(body["providers"], [])
            self.assertFalse(database_path(app_home).exists())
            self.assertFalse(app_home.exists())

    def test_preflight_endpoint_reports_handler_missing(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_low_risk_handlerless_provider_fixture(plugin_source_root)
            write_low_risk_handlerless_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                LOW_HANDLERLESS_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": LOW_HANDLERLESS_CALLER_PLUGIN_ID,
                    "capability_name": LOW_HANDLERLESS_CAPABILITY_NAME,
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(body["preflight_state"], "handler_missing")
        self.assertEqual(body["admission_state"], "admitted")
        self.assertEqual(body["selected_provider_id"], LOW_HANDLERLESS_PROVIDER_ID)
        self.assertFalse(body["handler_ready"])
        self.assertFalse(body["selected_provider_handler_registered"])
        self.assertEqual(body["provider_handler_count"], 0)
        self.assertFalse(body["providers"][0]["handler_registered"])

    def test_preflight_endpoint_reports_not_routed_for_unknown_provider(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                HIGH_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                HIGH_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": HIGH_CALLER_PLUGIN_ID,
                    "capability_name": HIGH_CAPABILITY_NAME,
                    "provider_id": "ai.branespace.fixture.missing.default",
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["preflight_state"], "not_routed")
        self.assertEqual(body["admission_state"], "not_routed")
        self.assertEqual(body["route_state"], "invalid_provider")
        self.assertIsNone(body["selected_provider_id"])
        self.assertIsNone(body["permission_allowed"])

    def test_preflight_endpoint_reports_admission_denied(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                HIGH_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                HIGH_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": HIGH_CALLER_PLUGIN_ID,
                    "capability_name": HIGH_CAPABILITY_NAME,
                    "provider_id": HIGH_PROVIDER_ID,
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["preflight_state"], "admission_denied")
        self.assertEqual(body["preflight_reason"], HIGH_RISK_REASON)
        self.assertEqual(body["admission_state"], "denied")
        self.assertEqual(body["selected_provider_id"], HIGH_PROVIDER_ID)
        self.assertFalse(body["permission_allowed"])
        self.assertFalse(body["handler_ready"])

    def test_preflight_endpoint_reports_permission_gate_denied_before_grant_then_ready_after_grant(
        self,
    ) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            client = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            )
            params = {
                "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
                "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
                "provider_id": PERMISSION_GATE_PROVIDER_ID,
            }

            denied_response = client.get(
                "/api/v1/capability-invocations/preflight",
                params=params,
            )

            grant_permission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            ready_response = client.get(
                "/api/v1/capability-invocations/preflight",
                params=params,
            )

        self.assertEqual(denied_response.status_code, 200)
        denied = denied_response.json()
        self.assertEqual(denied["preflight_state"], "admission_denied")
        self.assertEqual(denied["preflight_reason"], HIGH_RISK_REASON)
        self.assertEqual(denied["admission_state"], "denied")
        self.assertEqual(denied["admission_reason"], HIGH_RISK_REASON)
        self.assertEqual(denied["selected_provider_id"], PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(
            denied["selected_provider_plugin_id"],
            PERMISSION_GATE_PROVIDER_PLUGIN_ID,
        )
        self.assertEqual(denied["selected_capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(denied["selected_risk_class"], "high")
        self.assertFalse(denied["permission_allowed"])
        self.assertEqual(denied["permission_reason"], HIGH_RISK_REASON)
        self.assertFalse(denied["handler_ready"])

        self.assertEqual(ready_response.status_code, 200)
        ready = ready_response.json()
        self.assertEqual(ready["preflight_state"], "ready")
        self.assertEqual(ready["preflight_reason"], GRANT_MATCHED_REASON)
        self.assertEqual(ready["admission_state"], "admitted")
        self.assertEqual(ready["admission_reason"], GRANT_MATCHED_REASON)
        self.assertEqual(ready["selected_provider_id"], PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(
            ready["selected_provider_plugin_id"],
            PERMISSION_GATE_PROVIDER_PLUGIN_ID,
        )
        self.assertEqual(ready["selected_capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(ready["selected_risk_class"], "high")
        self.assertTrue(ready["permission_allowed"])
        self.assertEqual(ready["permission_reason"], GRANT_MATCHED_REASON)
        self.assertTrue(ready["handler_ready"])

    def test_preflight_endpoint_reports_permission_gate_denied_after_revoked_grant(
        self,
    ) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            grant_and_revoke_permission_gate(app_home)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
                    "provider_id": PERMISSION_GATE_PROVIDER_ID,
                },
            )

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

    def test_preflight_endpoint_ignores_unsupported_query_parameters(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            client = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            )
            before_event_ids = event_ids(app_home)

            baseline_response = client.get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )
            unsupported_response = client.get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "command_origin": "local.http",
                    "payload_json": '{"probe": true}',
                    "plugin_source_root": "ignored",
                },
            )

            self.assertEqual(event_ids(app_home), before_event_ids)

        self.assertEqual(baseline_response.status_code, 200)
        self.assertEqual(unsupported_response.status_code, 200)
        self.assertEqual(unsupported_response.json(), baseline_response.json())
        body = unsupported_response.json()
        self.assertEqual(body["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(body["preflight_state"], "ready")
        response_repr = repr(body)
        self.assertNotIn("local.http", response_repr)
        self.assertNotIn("payload_json", response_repr)
        self.assertNotIn('"probe": true', response_repr)
        self.assertNotIn("plugin_source_root", response_repr)

    def test_preflight_endpoint_does_not_invoke_provider_handler(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_raising_handler_provider_fixture(plugin_source_root)
            write_raising_handler_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                RAISING_HANDLER_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                RAISING_HANDLER_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": RAISING_HANDLER_CALLER_PLUGIN_ID,
                    "capability_name": RAISING_HANDLER_CAPABILITY_NAME,
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["preflight_state"], "ready")
        self.assertTrue(body["handler_ready"])

    def test_preflight_endpoint_does_not_record_runtime_observations(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)
            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            with TestClient(app) as client:
                before_event_types = event_types(app_home)
                self.assertIn(RUNTIME_OBSERVATION_EVENT_TYPE, before_event_types)
                response = client.get(
                    "/api/v1/capability-invocations/preflight",
                    params={
                        "caller_plugin_id": CALLER_PLUGIN_ID,
                        "capability_name": CAPABILITY_NAME,
                    },
                )
                after_event_types = event_types(app_home)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(after_event_types, before_event_types)
        self.assertNotIn(
            RUNTIME_OBSERVATION_EVENT_TYPE,
            after_event_types[len(before_event_types) :],
        )

    def test_preflight_endpoint_rejects_invalid_identifier_parameters(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            client = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            )

            for params in (
                {"caller_plugin_id": "", "capability_name": CAPABILITY_NAME},
                {"caller_plugin_id": " padded ", "capability_name": CAPABILITY_NAME},
                {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": ""},
                {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": " padded "},
                {
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "provider_id": "",
                },
                {
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "provider_id": " padded ",
                },
            ):
                with self.subTest(params=params):
                    response = client.get(
                        "/api/v1/capability-invocations/preflight",
                        params=params,
                    )

                    self.assertEqual(response.status_code, 422)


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
        ("/api/v1/capability-invocations/preflight", {}),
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
