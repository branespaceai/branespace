from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.governance.permissions import list_permission_grants
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.permissions.grants import PermissionGrantService


class PermissionGrantQueryTests(unittest.TestCase):
    def test_list_permission_grants_returns_bounded_filtered_grants(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            grant_permission(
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

            result = list_permission_grants(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name=None,
                limit=1,
            )

        self.assertEqual(result.app_home, app_home)
        self.assertIsNone(result.database_error)
        self.assertEqual(result.caller_plugin_id, "core.chat")
        self.assertIsNone(result.capability_name)
        self.assertEqual(result.limit, 1)
        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.grants[0].caller_plugin_id, "core.chat")
        self.assertEqual(result.grants[0].capability_name, "filesystem.read")
        self.assertEqual(result.grants[0].risk_class, "low")
        self.assertEqual(result.grants[0].granted_by, "system")

    def test_list_permission_grants_reports_missing_database_without_creating_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = list_permission_grants(
                home=app_home,
                caller_plugin_id=None,
                capability_name="filesystem.read",
            )

            self.assertEqual(result.app_home, app_home)
            self.assertEqual(result.database_error, "database missing")
            self.assertIsNone(result.caller_plugin_id)
            self.assertEqual(result.capability_name, "filesystem.read")
            self.assertEqual(result.limit, 50)
            self.assertEqual(result.returned_count, 0)
            self.assertEqual(result.grants, ())
            self.assertFalse(database_path(app_home).exists())


def grant_permission(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )


if __name__ == "__main__":
    unittest.main()
