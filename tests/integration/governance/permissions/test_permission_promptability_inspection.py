from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.governance.permissions import (
    inspect_system_permission_gate_promptability,
)
from tests.support.capabilities.admission import (
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    initialized_permission_gate_home,
    permission_grant_rows,
    plugin_lifecycle_rows,
)
from tests.support.capabilities.local_http import (
    assert_no_permission_prompt_events,
    event_types,
)


def inspect_gate(home: Path, **options):
    return inspect_system_permission_gate_promptability(
        home=home, plugin_source_roots=(PLUGIN_SOURCE_ROOT,), **options
    )


class PermissionPromptabilityInspectionTests(unittest.TestCase):
    def test_permission_gate_after_revoke_is_promptable_revoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            grant_and_revoke_permission_gate(app_home)
            before_event_types = event_types(app_home)
            before_grant_rows = permission_grant_rows(app_home)
            before_lifecycle_rows = plugin_lifecycle_rows(app_home)

            result = inspect_gate(app_home)

            self.assertEqual(result.effective_grant_state, "revoked")
            self.assertEqual(result.promptability, "promptable")
            self.assertEqual(result.preflight_state, "admission_denied")
            self.assertEqual(result.admission_state, "denied")
            self.assertFalse(result.permission_allowed)
            self.assertEqual(event_types(app_home), before_event_types)
            self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
            self.assertEqual(plugin_lifecycle_rows(app_home), before_lifecycle_rows)
            assert_no_permission_prompt_events(self, event_types(app_home))


if __name__ == "__main__":
    unittest.main()
