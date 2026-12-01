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
    write_cli_low_risk_handlerless_fixture,
)


class BranespaceCliTests(LocalCliTestCase):
    def test_permission_prompts_inspect_system_gate_reports_promptable_before_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe_caller",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "inspect-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission promptability: promptable", stdout)
            self.assertIn(
                "reason: permission grant required for selected high-risk provider",
                stdout,
            )
            self.assertIn(
                "caller_plugin_id: ai.branespace.system.permission_gate_probe_caller",
                stdout,
            )
            self.assertIn("capability: system.permission_gate_probe.observe", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.permission_gate_probe.default",
                stdout,
            )
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn("effective_grant_state: absent", stdout)
            self.assertIn("missing_subject_facts: none", stdout)
            self.assertNotIn(str(plugin_source_root), stdout)

    def test_permission_prompts_inspect_system_gate_reports_not_promptable_after_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT
            self.run_cli(["init", "--home", str(app_home)])
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe_caller",
                plugin_source_root,
            )
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.permission_gate_probe_caller",
                    "--capability-name",
                    "system.permission_gate_probe.observe",
                    "--risk-class",
                    "high",
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "inspect-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission promptability: not_promptable", stdout)
            self.assertIn("reason: permission already admitted", stdout)
            self.assertIn("effective_grant_state: active", stdout)
            self.assertIn("preflight_state: ready", stdout)

    def test_permission_prompts_recover_system_gate_recovers_before_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT
            self.run_cli(["init", "--home", str(app_home)])
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)
            before_recovery_grants, before_recovery_event_types = permission_grants_and_event_types(
                app_home
            )
            self.assertEqual(before_recovery_grants, ())

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "recover-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission recovery: recovered", stdout)
            self.assertIn(
                "reason: fixed system permission gate promptability recovered",
                stdout,
            )
            self.assertIn("promptability: promptable", stdout)
            self.assertIn(
                "promptability_reason: permission grant required for selected high-risk provider",
                stdout,
            )
            self.assertIn("effective_grant_state_before: absent", stdout)
            self.assertIn(
                "caller_plugin_id: ai.branespace.system.permission_gate_probe_caller",
                stdout,
            )
            self.assertIn("capability: system.permission_gate_probe.observe", stdout)
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn("grant_status: active", stdout)
            self.assertIn("granted_by: local-user", stdout)
            self.assertIn("already_granted: no", stdout)
            self.assertIn("reactivated: no", stdout)
            self.assertNotIn(str(plugin_source_root), stdout)
            self.assertNotIn(str(app_home), stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(grants[0].capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
            self.assertEqual(grants[0].status.value, "active")
            self.assertEqual(grants[0].granted_by, "local-user")
            self.assertEqual(
                event_types[len(before_recovery_event_types) :],
                ("kernel.permission.granted",),
            )

    def test_permission_prompts_recover_system_gate_refuses_after_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT
            self.run_cli(["init", "--home", str(app_home)])
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)
            self.run_cli(
                [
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
            )
            before_recovery_grants, before_recovery_event_types = permission_grants_and_event_types(
                app_home
            )
            self.assertEqual(len(before_recovery_grants), 1)
            self.assertEqual(before_recovery_grants[0].status.value, "active")
            self.assertEqual(before_recovery_grants[0].risk_class, RiskClass.HIGH)

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "recover-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Permission recovery: not_recovered", stdout)
            self.assertIn("promptability: not_promptable", stdout)
            self.assertIn("promptability_reason: permission already admitted", stdout)
            self.assertIn("effective_grant_state_before: active", stdout)
            self.assertIn("grant_status: none", stdout)
            self.assertNotIn(str(plugin_source_root), stdout)
            self.assertNotIn(str(app_home), stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(grants[0].capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
            self.assertEqual(grants[0].status.value, "active")
            self.assertEqual(event_types, before_recovery_event_types)

    def test_permission_prompts_recover_system_gate_reactivates_revoked_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT
            self.run_cli(["init", "--home", str(app_home)])
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)
            grant_command = [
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
            self.run_cli(grant_command)
            self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--risk-class",
                    "high",
                ]
            )
            before_recovery_grants, before_recovery_event_types = permission_grants_and_event_types(
                app_home
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "recover-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission recovery: recovered", stdout)
            self.assertIn("effective_grant_state_before: revoked", stdout)
            self.assertIn("grant_status: active", stdout)
            self.assertIn("reactivated: yes", stdout)
            self.assertNotIn(str(plugin_source_root), stdout)
            self.assertNotIn(str(app_home), stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(before_recovery_grants), 1)
            self.assertEqual(before_recovery_grants[0].status.value, "revoked")
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(grants[0].capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
            self.assertEqual(grants[0].status.value, "active")
            self.assertIsNone(grants[0].revoked_by)
            self.assertIsNone(grants[0].revoked_at)
            self.assertEqual(
                event_types[len(before_recovery_event_types) :],
                ("kernel.permission.granted",),
            )

    def test_permission_prompts_recover_system_gate_rejects_generic_controls(
        self,
    ) -> None:
        forbidden_args = (
            ("--caller-plugin-id", "ai.branespace.system.permission_gate_probe_caller"),
            ("--capability-name", "system.permission_gate_probe.observe"),
            ("--provider-id", "provider"),
            ("--payload-json", "{}"),
            ("--risk-class", "high"),
            ("--source-surface", "local_http"),
            ("--prompt-id", "prompt-1"),
            ("--request-id", "request-1"),
            ("--idempotency-key", "idem-1"),
            ("--source-root", str(CONFORMANCE_PLUGIN_SOURCE_ROOT)),
        )

        for flag, value in forbidden_args:
            with self.subTest(flag=flag):
                code, stdout, stderr = self.run_cli(
                    ["permission-prompts", "recover-system-gate", flag, value]
                )

                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("unrecognized arguments", stderr)
                self.assertIn(flag, stderr)

    def test_capability_admissions_inspect_reports_admitted_probe_request(self) -> None:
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
                    "capability-admissions",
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
            self.assertIn("Capability admission: admitted", stdout)
            self.assertIn("reason: declared low-risk capability allowed.", stdout)
            self.assertIn("route_state: selected", stdout)
            self.assertIn("permission_allowed: yes", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.provider_probe.default",
                stdout,
            )
            self.assertIn("provider_omitted_count: 0", stdout)

    def _inspect_probe(self, command: str, action: str, home: Path) -> tuple[int, str, str]:
        return self.run_cli(
            [
                command,
                action,
                "--home",
                str(home),
                "--caller-plugin-id",
                "ai.branespace.system.caller_probe",
                "--capability-name",
                "system.provider_probe.observe",
                "--plugin-source-root",
                str(CONFORMANCE_PLUGIN_SOURCE_ROOT),
            ]
        )

    def _assert_missing_storage_recovery(self, command: str, action: str) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            unbound = ensure_home(root / "unbound")
            self.assertEqual(
                self._inspect_probe(command, action, unbound),
                (
                    1,
                    "",
                    "Branespace storage recovery required: "
                    "Core storage binding has not been initialized.\n",
                ),
            )
            self.assertFalse(database_path(unbound).exists())

            initialized = root / "initialized"
            code, stdout, stderr = self.run_cli(["init", "--home", str(initialized)])
            self.assertEqual(code, 0, stdout + stderr)
            before = permission_grants_and_event_types(initialized)
            database = database_path(initialized)
            preserved = database.rename(root / "preserved.sqlite")
            self.assertEqual(
                self._inspect_probe(command, action, initialized),
                (
                    1,
                    "",
                    "Branespace storage recovery required: "
                    "Selected Core store is missing; recovery is required.\n",
                ),
            )
            self.assertFalse(any(database.parent.glob(f"{database.name}*")))
            preserved.rename(database)
            self.assertEqual(permission_grants_and_event_types(initialized), before)

    def _assert_absent_home_inspection(
        self, command: str, action: str, *expected_lines: str
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / "absent"
            code, stdout, stderr = self._inspect_probe(command, action, home)
            self.assertEqual((code, stderr), (0, ""))
            self.assertFalse(home.exists())
            for line in (
                "reason: database unavailable (Core storage binding has not been initialized.)",
                "selected_provider_id: none",
                "permission_allowed: none",
                *expected_lines,
            ):
                self.assertIn(line, stdout.splitlines())

    def test_capability_admissions_inspect_reports_missing_database_unavailable(
        self,
    ) -> None:
        self._assert_absent_home_inspection(
            "capability-admissions", "inspect", "Capability admission: unavailable"
        )
        self._assert_missing_storage_recovery("capability-admissions", "inspect")

    def test_capability_admissions_inspect_rejects_invalid_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-admissions",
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

    def test_capability_invocations_preflight_reports_ready_probe_request(self) -> None:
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
                    "capability-invocations",
                    "preflight",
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
            self.assertIn("Capability invocation preflight: ready", stdout)
            self.assertIn("reason: declared low-risk capability allowed.", stdout)
            self.assertIn(
                "command_name: kernel.capability_invocations.invoke",
                stdout,
            )
            self.assertIn("command_origin: local.cli", stdout)
            self.assertIn("command_allowed: yes", stdout)
            self.assertIn("admission_state: admitted", stdout)
            self.assertIn("route_state: selected", stdout)
            self.assertIn("permission_allowed: yes", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.provider_probe.default",
                stdout,
            )
            self.assertIn("handler_ready: yes", stdout)
            self.assertIn("selected_provider_handler_registered: yes", stdout)
            self.assertIn("provider_handler_count: 1", stdout)
            self.assertIn("    handler_registered: yes", stdout)

    def test_capability_invocations_preflight_reports_handler_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugins"
            provider_plugin_id, caller_plugin_id, capability_name, provider_id = (
                write_cli_low_risk_handlerless_fixture(plugin_source_root)
            )
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(app_home, provider_plugin_id, plugin_source_root)
            self.install_enable_activate(app_home, caller_plugin_id, plugin_source_root)

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    caller_plugin_id,
                    "--capability-name",
                    capability_name,
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation preflight: handler_missing", stdout)
            self.assertIn("reason: selected provider has no registered handler.", stdout)
            self.assertIn(f"selected_provider_id: {provider_id}", stdout)
            self.assertIn("permission_allowed: yes", stdout)
            self.assertIn("handler_ready: no", stdout)
            self.assertIn("selected_provider_handler_registered: no", stdout)
            self.assertIn("provider_handler_count: 0", stdout)
            self.assertIn("    handler_registered: no", stdout)

    def test_capability_invocations_preflight_reports_missing_database_unavailable(
        self,
    ) -> None:
        self._assert_absent_home_inspection(
            "capability-invocations",
            "preflight",
            "Capability invocation preflight: unavailable",
            "admission_state: unavailable",
            "handler_ready: unknown",
            "provider_handler_count: 0",
        )
        self._assert_missing_storage_recovery("capability-invocations", "preflight")

    def test_capability_invocations_preflight_rejects_invalid_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "preflight",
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

    def test_capability_invocations_preflight_does_not_accept_command_origin(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--command-origin",
                    "local.http",
                ]
            )

            self.assertEqual(code, 2)
            self.assertEqual(stdout, "")
            self.assertIn("unrecognized arguments: --command-origin local.http", stderr)
            self.assertFalse(app_home.exists())


if __name__ == "__main__":
    unittest.main()
