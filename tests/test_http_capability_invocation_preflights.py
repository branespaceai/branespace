from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.server.capability_invocation_preflights import (
    AppCapabilityInvocationPreflightReader,
)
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
