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
)
from tests.support.substrate.cli import (
    LocalCliTestCase,
    permission_change_args,
)


class BranespaceCliTests(LocalCliTestCase):
    def test_permission_grants_list_reports_revoked_lifecycle_fields(self) -> None:
        with self.initialized_cli_home() as app_home:
            self.run_cli(
                permission_change_args(app_home, "grant", "core.chat", "filesystem.write", "high")
            )
            self.run_cli(
                permission_change_args(
                    app_home,
                    "revoke",
                    "core.chat",
                    "filesystem.write",
                    "high",
                    "--actor-id",
                    "local-user",
                )
            )

            stdout = self.assert_cli_success(["permission-grants", "list", "--home", str(app_home)])
            self.assertIn("Permission grants: 1 returned (limit 50)", stdout)
            self.assertIn("  status: revoked", stdout)
            self.assertIn("  revoked_by: local-user", stdout)
            self.assertRegex(stdout, r"  revoked_at: 20\d\d-")

    def test_permission_grants_list_reports_missing_database_without_creating_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            stdout = self.assert_cli_success(
                [
                    "permission-grants",
                    "list",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    "filesystem.read",
                ]
            )
            self.assertIn(f"Branespace home: {resolve_home(app_home)}", stdout)
            self.assertIn("  caller_plugin_id: all", stdout)
            self.assertIn("  capability_name: filesystem.read", stdout)
            self.assertIn(
                "Permission grant registry: unavailable (Permission persistence is unavailable.)",
                stdout,
            )
            self.assertNotIn("Grants:", stdout)
            self.assertFalse(app_home.exists())

    def test_permission_grants_audit_filters_and_paginates(self) -> None:
        with self.initialized_cli_home() as app_home:
            self.run_cli(
                permission_change_args(app_home, "grant", "core.chat", "filesystem.write", "high")
            )
            self.run_cli(
                permission_change_args(app_home, "grant", "core.mail", "network.send", "high")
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

    def test_permission_grants_audit_prints_invalid_entries_without_raw_payload(
        self,
    ) -> None:
        with self.initialized_cli_home() as app_home:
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
                ["permission-grants", "audit", "--home", str(app_home)]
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
