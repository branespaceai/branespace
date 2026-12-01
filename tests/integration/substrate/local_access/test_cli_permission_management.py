from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.permissions import RiskClass
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT
from tests.support.substrate.cli import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    LocalCliTestCase,
    permission_grants_and_event_types,
    write_manifest,
)


class BranespaceCliTests(LocalCliTestCase):
    def test_permission_grants_grant_persists_grant_and_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            _, initial_event_types = permission_grants_and_event_types(app_home)

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Granted permission", stdout)
            self.assertIn("capability: filesystem.write", stdout)
            self.assertIn("risk_class: high", stdout)
            self.assertIn("granted_by: local-user", stdout)
            self.assertIn("already_granted: no", stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, "core.chat")
            self.assertEqual(grants[0].capability_name, "filesystem.write")
            self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
            self.assertEqual(grants[0].granted_by, "local-user")
            self.assertEqual(
                event_types[len(initial_event_types) :], ("kernel.permission.granted",)
            )

    def test_permission_grants_grant_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            _, initial_event_types = permission_grants_and_event_types(app_home)
            command = [
                "permission-grants",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                "core.chat",
                "--capability-name",
                "filesystem.write",
                "--risk-class",
                "high",
            ]

            first_code, first_stdout, first_stderr = self.run_cli(command)
            second_code, second_stdout, second_stderr = self.run_cli(command)

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertIn("Granted permission", first_stdout)
            self.assertIn("granted_by: unknown", first_stdout)
            self.assertIn("already_granted: no", first_stdout)
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn("Permission already granted", second_stdout)
            self.assertIn("granted_by: unknown", second_stdout)
            self.assertIn("already_granted: yes", second_stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(event_types, (*initial_event_types, "kernel.permission.granted"))

    def test_permission_grants_grant_permission_gate_tuple_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)
            command = [
                "permission-grants",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                PERMISSION_GATE_CALLER_PLUGIN_ID,
                "--capability-name",
                PERMISSION_GATE_CAPABILITY_NAME,
                "--risk-class",
                "high",
            ]

            first_code, first_stdout, first_stderr = self.run_cli(command)
            second_code, second_stdout, second_stderr = self.run_cli(command)

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertIn("Granted permission", first_stdout)
            self.assertIn(f"capability: {PERMISSION_GATE_CAPABILITY_NAME}", first_stdout)
            self.assertIn("risk_class: high", first_stdout)
            self.assertIn("already_granted: no", first_stdout)
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn("Permission already granted", second_stdout)
            self.assertIn("already_granted: yes", second_stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(grants[0].capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
            self.assertEqual(event_types.count("kernel.permission.granted"), 1)

    def test_permission_grants_grant_rejects_invalid_risk_class(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            _, initial_event_types = permission_grants_and_event_types(app_home)

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "extreme",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("risk_class is not supported", stderr)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(grants, ())
            self.assertEqual(event_types, initial_event_types)

    def test_permission_grants_grant_reports_missing_database_without_creating_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertEqual(
                stderr,
                f"Permission persistence is unavailable. app_home does not exist: {app_home}\n",
            )
            self.assertFalse(app_home.exists())

    def test_permission_grants_revoke_marks_grant_revoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            _, initial_event_types = permission_grants_and_event_types(app_home)
            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )
            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)

            revoke_code, revoke_stdout, revoke_stderr = self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(revoke_code, 0)
            self.assertEqual(revoke_stderr, "")
            self.assertIn("Revoked permission: core.chat", revoke_stdout)
            self.assertIn("capability: filesystem.write", revoke_stdout)
            self.assertIn("risk_class: high", revoke_stdout)
            self.assertIn("status: revoked", revoke_stdout)
            self.assertIn("revoked_by: local-user", revoke_stdout)
            self.assertIn("grant_found: yes", revoke_stdout)
            self.assertIn("already_revoked: no", revoke_stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].status.value, "revoked")
            self.assertEqual(
                event_types[len(initial_event_types) :],
                (
                    "kernel.permission.granted",
                    "kernel.permission.revoked",
                ),
            )

    def test_permission_grants_revoke_is_idempotent_for_missing_tuple(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            _, initial_event_types = permission_grants_and_event_types(app_home)

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission already revoked: core.chat", stdout)
            self.assertIn("grant_found: no", stdout)
            self.assertIn("already_revoked: yes", stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(grants, ())
            self.assertEqual(event_types, initial_event_types)

    def test_permission_grants_grant_reactivates_revoked_tuple(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            _, initial_event_types = permission_grants_and_event_types(app_home)
            grant_command = [
                "permission-grants",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                "core.chat",
                "--capability-name",
                "filesystem.write",
                "--risk-class",
                "high",
            ]
            self.run_cli(grant_command)
            self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )

            code, stdout, stderr = self.run_cli(grant_command)

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Reactivated permission: core.chat", stdout)
            self.assertIn("status: active", stdout)
            self.assertIn("reactivated: yes", stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].status.value, "active")
            self.assertEqual(
                event_types,
                (
                    *initial_event_types,
                    "kernel.permission.granted",
                    "kernel.permission.revoked",
                    "kernel.permission.granted",
                ),
            )

    def test_permission_decisions_inspect_reports_allowed_probe_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.caller_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission decision: allowed", stdout)
            self.assertIn("reason: declared low-risk capability allowed.", stdout)
            self.assertIn("provider_id: ai.branespace.system.provider_probe.default", stdout)
            self.assertIn("risk_class: low", stdout)
            self.assertIn("caller_active: yes", stdout)
            self.assertIn("caller_declares_capability: yes", stdout)

    def test_permission_decisions_inspect_reports_denied_broker_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission decision: denied", stdout)
            self.assertIn("reason: caller plugin is not registered.", stdout)
            self.assertIn("provider_status: unambiguous", stdout)
            self.assertIn("caller_active: no", stdout)

    def test_permission_decisions_inspect_reports_unavailable_missing_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual((code, stdout), (1, ""))
            self.assertEqual(
                stderr,
                "Branespace storage recovery required: Core storage binding has not been initialized.\n",
            )
            self.assertFalse(database_path(app_home).exists())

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
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.fixture.broken_runtime",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission decision: unavailable", stdout)
            self.assertIn(
                "reason: runtime loading unavailable "
                "(failed_import_count=1, failed_entrypoint_count=0, "
                "failed_provider_validation_count=0)",
                stdout,
            )
            self.assertIn("runtime_failed_import_count: 1", stdout)

    def test_permission_decisions_inspect_rejects_invalid_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    " padded ",
                    "--capability-name",
                    "system.provider_probe.observe",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("caller_plugin_id must not be empty or padded.", stderr)
            self.assertFalse(app_home.exists())


if __name__ == "__main__":
    unittest.main()
