from __future__ import annotations

import importlib
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.governance.permissions.commands import (
    PERMISSION_GRANTS_GRANT_COMMAND,
    PERMISSION_GRANTS_REVOKE_COMMAND,
    PermissionGrantCommandError,
    grant_permission,
    revoke_permission,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

HTTP_ORIGIN = "local.http"


class PermissionGrantCommandTests(unittest.TestCase):
    def test_permission_grant_command_constant_is_defined_in_command_module(self) -> None:
        self.assertEqual(
            PERMISSION_GRANTS_GRANT_COMMAND,
            "kernel.permission_grants.grant",
        )

    def test_permission_revoke_command_constant_is_defined_in_command_module(self) -> None:
        self.assertEqual(
            PERMISSION_GRANTS_REVOKE_COMMAND,
            "kernel.permission_grants.revoke",
        )

    def test_read_only_permission_package_does_not_import_command_module(self) -> None:
        package_name = "branespace.app.services.governance.permissions"
        command_module_name = f"{package_name}.commands"
        package_module = sys.modules.pop(package_name, None)
        command_module = sys.modules.pop(command_module_name, None)
        try:
            permissions = importlib.import_module(package_name)

            self.assertNotIn(command_module_name, sys.modules)
            self.assertNotIn("grant_permission", permissions.__all__)
            self.assertFalse(hasattr(permissions, "grant_permission"))
        finally:
            sys.modules.pop(package_name, None)
            sys.modules.pop(command_module_name, None)
            if package_module is not None:
                sys.modules[package_name] = package_module
            if command_module is not None:
                sys.modules[command_module_name] = command_module

    def test_grant_denies_http_origin_before_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionGrantCommandError,
                "command kernel.permission_grants.grant is not allowed from origin local.http",
            ):
                grant_permission(
                    home=app_home,
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class="high",
                    command_origin=HTTP_ORIGIN,
                )

            self.assertFalse(app_home.exists())

    def test_revoke_denies_http_origin_before_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionGrantCommandError,
                "command kernel.permission_grants.revoke is not allowed from origin local.http",
            ):
                revoke_permission(
                    home=app_home,
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class="high",
                    command_origin=HTTP_ORIGIN,
                )

            self.assertFalse(app_home.exists())

    def test_grant_reports_uninitialized_home_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            with self.assertRaisesRegex(
                PermissionGrantCommandError,
                "Branespace home is not initialized; run `branespace init` first.",
            ):
                grant_permission(
                    home=app_home,
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class="high",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            self.assertFalse(database_path(app_home).exists())

    def test_grant_wraps_invalid_permission_grant_storage_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = invalid_database_home(Path(tmpdir))
            self.assertTrue(database_path(app_home).is_file())

            with self.assertRaisesRegex(
                PermissionGrantCommandError,
                "Permission grant command failed:",
            ):
                grant_permission(
                    home=app_home,
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class="high",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

    def test_grant_creates_one_grant_and_one_event_then_reuses_existing_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            first = grant_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )
            second = grant_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            self.assertEqual(
                grant_keys(app_home),
                (("core.chat", "filesystem.write", "high"),),
            )
            self.assertEqual(event_types(app_home), ("kernel.permission.granted",))
            self.assertFalse(first.already_granted)
            self.assertTrue(second.already_granted)
            self.assertEqual(first.caller_plugin_id, "core.chat")
            self.assertEqual(first.capability_name, "filesystem.write")
            self.assertEqual(first.risk_class, "high")
            self.assertEqual(first.granted_by, "local-user")
            self.assertEqual(first.granted_at, second.granted_at)

    def test_revoke_active_grant_marks_revoked_and_appends_event_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            grant_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="grant-user",
            )

            first = revoke_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="revoke-user",
            )
            second = revoke_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="revoke-user",
            )

            self.assertTrue(first.grant_found)
            self.assertFalse(first.already_revoked)
            self.assertEqual(first.status, "revoked")
            self.assertEqual(first.revoked_by, "revoke-user")
            self.assertTrue(second.grant_found)
            self.assertTrue(second.already_revoked)
            self.assertEqual(
                event_types(app_home),
                (
                    "kernel.permission.granted",
                    "kernel.permission.revoked",
                ),
            )

    def test_revoke_missing_grant_is_idempotent_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            result = revoke_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            self.assertFalse(result.grant_found)
            self.assertTrue(result.already_revoked)
            self.assertEqual(result.status, "revoked")
            self.assertIsNone(result.revoked_by)
            self.assertIsNone(result.revoked_at)
            self.assertEqual(grant_keys(app_home), ())
            self.assertEqual(event_types(app_home), ())

    def test_invalid_risk_class_writes_no_grants_or_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            with self.assertRaisesRegex(PermissionGrantCommandError, "risk_class"):
                grant_permission(
                    home=app_home,
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class="extreme",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            self.assertEqual(grant_keys(app_home), ())
            self.assertEqual(event_types(app_home), ())


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def invalid_database_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    with closing(connect_database(database_path(app_home))):
        pass
    return app_home


def grant_keys(app_home: Path) -> tuple[tuple[str, str, str], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            (
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
            )
            for grant in SQLitePermissionGrantStore(connection).list_grants()
        )


def event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


if __name__ == "__main__":
    unittest.main()
