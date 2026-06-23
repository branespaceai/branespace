from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient  # noqa: F401

from branespace.app.server.capability_invocation_preflights import (
    AppCapabilityInvocationPreflightReader,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_capability_admission_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    LOW_RISK_REASON,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    initialized_home,
    install_enable_activate_plugin,
)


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
