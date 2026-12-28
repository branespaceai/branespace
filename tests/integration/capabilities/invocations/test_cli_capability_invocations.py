from __future__ import annotations

import unittest
from pathlib import Path

from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from tests.support.capabilities.admission import event_types as read_event_types
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT
from tests.support.substrate.cli import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    LocalCliTestCase,
    permission_change_args,
)


def probe_invoke_args(home: Path, payload: str, *options: str) -> list[str]:
    return [
        "capability-invocations",
        "invoke",
        "--home",
        str(home),
        "--caller-plugin-id",
        "ai.branespace.system.caller_probe",
        "--capability-name",
        "system.provider_probe.observe",
        "--payload-json",
        payload,
        *options,
    ]


def permission_gate_invoke_args(home: Path) -> list[str]:
    return [
        "capability-invocations",
        "invoke",
        "--home",
        str(home),
        "--caller-plugin-id",
        PERMISSION_GATE_CALLER_PLUGIN_ID,
        "--capability-name",
        PERMISSION_GATE_CAPABILITY_NAME,
        "--provider-id",
        PERMISSION_GATE_PROVIDER_ID,
        "--payload-json",
        "{}",
        "--plugin-source-root",
        str(CONFORMANCE_PLUGIN_SOURCE_ROOT),
    ]


class BranespaceCliTests(LocalCliTestCase):
    def test_capability_invocations_invoke_permission_gate_denies_after_revoke_with_trace(
        self,
    ) -> None:
        with self.initialized_cli_home() as app_home:
            self.install_enable_activate_permission_gate_plugins(
                app_home, CONFORMANCE_PLUGIN_SOURCE_ROOT
            )

            self.assert_cli_success(
                permission_change_args(
                    app_home,
                    "grant",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "high",
                )
            )

            self.assert_cli_success(
                permission_change_args(
                    app_home,
                    "revoke",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "high",
                    "--actor-id",
                    "local-user",
                )
            )

            code, stdout, stderr = self.run_cli(permission_gate_invoke_args(app_home))

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: admission_denied", stdout)
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn("trace_state: recorded", stdout)
            event_types = read_event_types(app_home)
            self.assertEqual(event_types.count("kernel.permission.revoked"), 1)
            self.assertIn(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, event_types)


if __name__ == "__main__":
    unittest.main()
