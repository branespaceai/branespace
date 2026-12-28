from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.capabilities.admissions import inspect_capability_admission
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from tests.integration.governance.permissions.grant_fixture import (
    grant_permission,
)
from tests.support.capabilities.admission import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    initialized_permission_gate_home,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


def _grant_gate(home: Path) -> None:
    grant_permission(
        home, PERMISSION_GATE_CALLER_PLUGIN_ID, PERMISSION_GATE_CAPABILITY_NAME, RiskClass.HIGH
    )


class PermissionGrantQueryTests(unittest.TestCase):
    def test_admission_rejects_runtime_from_other_store_and_stale_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_permission_gate_home(root / "first")
            other_home = initialized_home(root / "other")
            _grant_gate(app_home)
            with load_plugin_runtime_providers(
                home=app_home, plugin_source_roots=(PLUGIN_SOURCE_ROOT,)
            ) as runtime:

                def inspect(provider=None):
                    return inspect_capability_admission(
                        home=app_home,
                        caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                        capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                        runtime_loading_result=runtime,
                        storage_provider=provider,
                    )

                self.assertEqual(inspect().admission_state, "admitted")
                self.assertEqual(
                    inspect(sqlite_storage_provider(app_home)).admission_state, "admitted"
                )
                result = inspect(sqlite_storage_provider(other_home))
                self.assertFalse(result.admission_available)
                self.assertIsNone(result.permission_allowed)
                self.assertIsNotNone(result.grant_read_error)
                disable_plugin(
                    home=app_home,
                    plugin_id=PERMISSION_GATE_PROVIDER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
                result = inspect()
            self.assertFalse(result.admission_available)
            self.assertIsNone(result.permission_allowed)
            self.assertEqual(
                result.grant_read_error,
                "Permission grants contradict canonical authority or are unavailable.",
            )


if __name__ == "__main__":
    unittest.main()
