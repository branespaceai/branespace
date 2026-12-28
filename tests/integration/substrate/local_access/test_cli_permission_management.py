from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT
from tests.support.substrate.cli import (
    LocalCliTestCase,
    permission_change_args,
    permission_grants_and_event_types,
    probe_args,
    write_manifest,
)


class BranespaceCliTests(LocalCliTestCase):
    def test_permission_grants_grant_reports_missing_database_without_creating_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir).resolve() / ".branespace"

            code, stdout, stderr = self.run_cli(
                permission_change_args(app_home, "grant", "core.chat", "filesystem.write", "high")
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertEqual(
                stderr,
                f"Permission persistence is unavailable. app_home does not exist: {app_home}\n",
            )
            self.assertFalse(app_home.exists())

    def test_permission_grants_revoke_is_idempotent_for_missing_tuple(self) -> None:
        with self.initialized_cli_home() as app_home:
            _, initial_event_types = permission_grants_and_event_types(app_home)

            stdout = self.assert_cli_success(
                permission_change_args(app_home, "revoke", "core.chat", "filesystem.write", "high")
            )
            self.assertIn("Permission already revoked: core.chat", stdout)
            self.assertIn("grant_found: no", stdout)
            self.assertIn("already_revoked: yes", stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(grants, ())
            self.assertEqual(event_types, initial_event_types)

    def test_permission_decisions_inspect_reports_denied_broker_decision(self) -> None:
        with self.initialized_cli_home() as app_home:
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )

            stdout = self.assert_cli_success(
                probe_args("permission-decisions", "inspect", app_home, plugin_source_root)
            )
            self.assertIn("Permission decision: denied", stdout)
            self.assertIn("reason: caller plugin is not registered.", stdout)
            self.assertIn("provider_status: unambiguous", stdout)
            self.assertIn("caller_active: no", stdout)

    def test_permission_decisions_inspect_reports_unavailable_runtime_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugins"
            write_manifest(
                plugin_source_root / "broken_runtime" / "plugin.json",
                plugin_id="ai.branespace.fixture.broken_runtime",
                provides=("system.provider_probe.observe",),
                entrypoints={"python": "missing_runtime:register"},
            )
            self.init_cli_home(app_home)
            self.install_enable_activate(
                app_home,
                "ai.branespace.fixture.broken_runtime",
                plugin_source_root,
            )

            stdout = self.assert_cli_success(
                probe_args("permission-decisions", "inspect", app_home, plugin_source_root)
            )
            self.assertIn("Permission decision: unavailable", stdout)
            self.assertIn(
                "reason: runtime loading unavailable "
                "(failed_import_count=1, failed_entrypoint_count=0, "
                "failed_provider_validation_count=0)",
                stdout,
            )
            self.assertIn("runtime_failed_import_count: 1", stdout)

    def test_permission_decisions_inspect_rejects_invalid_input(self) -> None:
        self.assert_padded_caller_rejected("permission-decisions", "inspect")


if __name__ == "__main__":
    unittest.main()
