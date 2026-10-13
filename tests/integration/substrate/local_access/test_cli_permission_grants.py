from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    RiskClass,
)
from tests.support.substrate.cli import (
    LocalCliTestCase,
    grant_permission,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class BranespaceCliTests(LocalCliTestCase):
    def test_permission_grants_list_reports_bounded_filtered_grants(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            expected = grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            )
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            grant_permission(
                app_home,
                caller_plugin_id="core.agent",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "list",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--limit",
                    "1",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn(f"Branespace home: {resolve_home(app_home)}", stdout)
            self.assertIn("Filters:", stdout)
            self.assertIn("  caller_plugin_id: core.chat", stdout)
            self.assertIn("  capability_name: all", stdout)
            self.assertIn("Permission grants: 1 returned (limit 1)", stdout)
            self.assertIn("Grants:", stdout)
            self.assertIn(expected.caller_plugin_id, stdout)
            self.assertIn(f"  capability: {expected.capability_name}", stdout)
            self.assertIn(f"  risk_class: {expected.risk_class.value}", stdout)
            self.assertIn("  granted_by: system", stdout)
            self.assertIn(f"  granted_at: {expected.granted_at}", stdout)
            self.assertIn("  status: active", stdout)
            self.assertIn("  revoked_by: none", stdout)
            self.assertIn("  revoked_at: none", stdout)
            self.assertNotIn("filesystem.write", stdout)
            self.assertNotIn("core.agent", stdout)

    def test_permission_grants_list_reports_revoked_lifecycle_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            self.run_cli(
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
                    "--actor-id",
                    "local-user",
                ]
            )

            code, stdout, stderr = self.run_cli(
                ["permission-grants", "list", "--home", str(app_home)]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission grants: 1 returned (limit 50)", stdout)
            self.assertIn("  status: revoked", stdout)
            self.assertIn("  revoked_by: local-user", stdout)
            self.assertRegex(stdout, r"  revoked_at: 20\d\d-")

    def test_permission_grants_list_reports_missing_database_without_creating_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "list",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    "filesystem.read",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn(f"Branespace home: {resolve_home(app_home)}", stdout)
            self.assertIn("  caller_plugin_id: all", stdout)
            self.assertIn("  capability_name: filesystem.read", stdout)
            self.assertIn(
                "Permission grant registry: unavailable (Permission persistence is unavailable.)",
                stdout,
            )
            self.assertNotIn("Grants:", stdout)
            self.assertFalse(app_home.exists())

    def test_permission_grants_audit_lists_grant_revoke_and_regrant_history(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.run_cli(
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
                    "grant-user",
                ]
            )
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
                    "--actor-id",
                    "revoke-user",
                ]
            )
            self.run_cli(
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
                    "grant-user-2",
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Permission grant audit entries: 3 returned (limit 50)", stdout)
        self.assertIn("database_error: none", stdout)
        self.assertIn("invalid_entry_count: 0", stdout)
        self.assertIn("action: granted", stdout)
        self.assertIn("action: revoked", stdout)
        self.assertIn("actor_id: grant-user", stdout)
        self.assertIn("actor_id: revoke-user", stdout)
        self.assertIn("actor_id: grant-user-2", stdout)
        self.assertIn("caller_plugin_id: core.chat", stdout)
        self.assertIn("capability_name: filesystem.write", stdout)
        self.assertIn("risk_class: high", stdout)
        self.assertIn("invalid_entries: none", stdout)

    def test_permission_grants_audit_filters_and_paginates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.run_cli(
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
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.mail",
                    "--capability-name",
                    "network.send",
                    "--risk-class",
                    "high",
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.mail",
                    "--capability-name",
                    "network.send",
                    "--limit",
                    "1",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("caller_plugin_id: core.mail", stdout)
        self.assertIn("capability_name: network.send", stdout)
        self.assertIn("Permission grant audit entries: 1 returned (limit 1)", stdout)
        self.assertIn("capability_name: network.send", stdout)
        self.assertNotIn("filesystem.write", stdout)

    def test_permission_grants_audit_missing_database_exits_zero_without_creating_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Permission grant audit entries: 0 returned", stdout)
            self.assertIn("database_error: Permission persistence is unavailable.", stdout)
            self.assertFalse(database_path(app_home).exists())

    def test_permission_grants_audit_rejects_invalid_limit_and_plugin_source_root(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                    "--limit",
                    "0",
                ]
            )
            self.assertEqual(code, 1, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertIn("limit must be between 1 and 100", stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )
            self.assertEqual(code, 2, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertIn("unrecognized arguments: --plugin-source-root", stderr)

    def test_permission_grants_audit_prints_invalid_entries_without_raw_payload(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteEventStore(connection).append(
                    event_type=PERMISSION_GRANTED_EVENT_TYPE,
                    actor_id="grant-user",
                    source=PERMISSION_EVENT_SOURCE,
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                        "note": "never-print-this",
                    },
                )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Permission grant audit entries: 0 returned", stdout)
        self.assertIn("invalid_entry_count: 1", stdout)
        self.assertIn("invalid_entries:", stdout)
        self.assertIn("event_type: kernel.permission.granted", stdout)
        self.assertIn("Permission audit event is invalid.", stdout)
        self.assertNotIn("never-print-this", stdout)
        self.assertNotIn("note", stdout)
        self.assertNotIn("Traceback", stdout)
        self.assertNotIn("Traceback", stderr)


if __name__ == "__main__":
    unittest.main()
