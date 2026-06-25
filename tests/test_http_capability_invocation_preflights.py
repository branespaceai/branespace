from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient  # noqa: F401

from branespace.app.server.capability_invocation_preflights import (
    AppCapabilityInvocationPreflightReader,
)
from branespace.app.services.permissions.commands import grant_permission
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_capability_admission_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    GRANT_MATCHED_REASON,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    HIGH_RISK_REASON,
    LOW_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    event_types,
    grant_and_revoke_permission_gate,
    initialized_home,
    install_enable_activate_plugin,
    write_caller_fixture,
    write_provider_fixture,
)
from tests.test_capability_invocation_preflight import (
    LOW_HANDLERLESS_CALLER_PLUGIN_ID,
    LOW_HANDLERLESS_CAPABILITY_NAME,
    LOW_HANDLERLESS_PROVIDER_ID,
    LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
    RAISING_HANDLER_CALLER_PLUGIN_ID,
    RAISING_HANDLER_CAPABILITY_NAME,
    RAISING_HANDLER_PROVIDER_PLUGIN_ID,
    write_low_risk_handlerless_caller_fixture,
    write_low_risk_handlerless_provider_fixture,
    write_raising_handler_caller_fixture,
    write_raising_handler_provider_fixture,
)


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
        from branespace.app.server.main import create_server_app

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

    def test_preflight_endpoint_reports_missing_database_without_creating_it(
        self,
    ) -> None:
        from branespace.app.server.main import create_server_app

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
            self.assertEqual(body["database_error"], "database missing")
            self.assertEqual(body["providers"], [])
            self.assertFalse(database_path(app_home).exists())
            self.assertFalse(app_home.exists())

    def test_preflight_endpoint_reports_handler_missing(self) -> None:
        from branespace.app.server.main import create_server_app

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
        from branespace.app.server.main import create_server_app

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
        from branespace.app.server.main import create_server_app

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
        from branespace.app.server.main import create_server_app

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
        from branespace.app.server.main import create_server_app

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
        from branespace.app.server.main import create_server_app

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
        from branespace.app.server.main import create_server_app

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
        from branespace.app.server.main import create_server_app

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
        from branespace.app.server.main import create_server_app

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
