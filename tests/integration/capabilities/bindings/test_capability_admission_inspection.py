from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.governance.capabilities.admissions import inspect_capability_admission
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    GRANT_MATCHED_REASON,
    HIGH_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    initialized_permission_gate_home,
)

_GATE_SELECTION = (
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
)
_GATE_INPUTS = dict(
    caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
    capability_name=PERMISSION_GATE_CAPABILITY_NAME,
    provider_id=PERMISSION_GATE_PROVIDER_ID,
)


def _inspect(home: Path, **changes):
    inputs = dict(
        home=home,
        caller_plugin_id=CALLER_PLUGIN_ID,
        capability_name=CAPABILITY_NAME,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
    )
    result = inspect_capability_admission(**(inputs | changes))
    if result.runtime_loading_result is not None:
        result.runtime_loading_result.close()
    return result


class CapabilityAdmissionInspectionTests(unittest.TestCase):
    def _assert_unavailable(self, result) -> None:
        self.assertFalse(result.admission_available)
        self.assertEqual(result.admission_state, "unavailable")
        self.assertIsNone(result.admission_reason)
        self.assertIsNone(result.route_state)
        self.assertIsNone(result.route_reason)
        self.assertIsNone(result.permission_allowed)
        self.assertIsNone(result.permission_reason)

    def _assert_high_risk_selection(self, result, selection, *, allowed: bool) -> None:
        reason = GRANT_MATCHED_REASON if allowed else HIGH_RISK_REASON
        self.assertTrue(result.admission_available)
        self.assertEqual(result.admission_state, "admitted" if allowed else "denied")
        self.assertEqual(result.admission_reason, reason)
        self.assertEqual(result.route_state, "selected")
        self.assertEqual(result.route_reason, "explicit provider matched capability.")
        self.assertEqual(
            (
                result.selected_provider_id,
                result.selected_provider_plugin_id,
                result.selected_capability_name,
            ),
            selection,
        )
        self.assertEqual(result.selected_risk_class, "high")
        self.assertIs(result.permission_allowed, allowed)
        self.assertEqual(result.permission_reason, reason)
        self.assertTrue(result.caller_active)
        self.assertTrue(result.caller_declares_capability)

    def test_repo_local_permission_gate_probe_denies_after_revoked_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            grant_and_revoke_permission_gate(app_home)
            result = _inspect(app_home, **_GATE_INPUTS)
            self._assert_high_risk_selection(result, _GATE_SELECTION, allowed=False)

    def _assert_not_routed(self, result, state: str, reason: str, *, providers: int) -> None:
        self.assertTrue(result.admission_available)
        self.assertEqual(result.admission_state, "not_routed")
        self.assertEqual(result.route_state, state)
        self.assertEqual(result.route_reason, reason)
        self.assertEqual(result.admission_reason, f"route {state} ({reason})")
        self.assertEqual(result.provider_count, providers)
        self.assertIsNone(result.selected_provider_id)
        self.assertIsNone(result.permission_allowed)
        self.assertIsNone(result.permission_reason)
        self.assertTrue(result.caller_active)
        self.assertTrue(result.caller_declares_capability)


if __name__ == "__main__":
    unittest.main()
