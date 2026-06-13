from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from json import dumps
from pathlib import Path

from branespace.app.runtime.status import local_kernel_status
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    Migration,
    connect_database,
    database_path,
    initialize_database,
    run_migrations,
)
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.plugins import PluginLifecycleState
from branespace.kernel.domain.status import StatusState


class LocalNodeStatusProbeTests(unittest.TestCase):
    def test_retired_kernel_migration_history_makes_status_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            retired_migration = Migration(
                version="0003",
                name="events",
                sql="SELECT 1;",
            )

            with closing(connect_database(database_path(app_home))) as connection:
                run_migrations(connection, [retired_migration])

            status = local_kernel_status(app_home)
            migrations = check_named(status.checks, "migrations")

        self.assertFalse(status.healthy)
        self.assertEqual(migrations.state, StatusState.FAIL)
        self.assertIn("unexpected migration 0003", migrations.detail)

    def test_kernel_migration_checksum_drift_makes_status_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    "UPDATE kernel_migrations SET checksum = ? WHERE version = ?",
                    ("bad-checksum", "0001"),
                )

            status = local_kernel_status(app_home)
            migrations = check_named(status.checks, "migrations")

        self.assertFalse(status.healthy)
        self.assertEqual(migrations.state, StatusState.FAIL)
        self.assertIn("checksum mismatch", migrations.detail)

    def test_status_does_not_scan_repo_plugin_sources_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            status = local_kernel_status(app_home)
            source_manifests = check_named(status.checks, "source plugin manifests")

        self.assertTrue(status.healthy)
        self.assertEqual(source_manifests.state, StatusState.PASS)
        self.assertEqual(source_manifests.detail, "0 discovered, 0 invalid, 0 conflicts")

    def test_status_reports_explicit_plugin_source_catalog_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
                provides=("fixture.echo",),
            )

            status = local_kernel_status(app_home, plugin_source_roots=[plugin_source_root])
            source_manifests = check_named(status.checks, "source plugin manifests")
            installed_plugins = check_named(status.checks, "installed plugins")
            enabled_plugins = check_named(status.checks, "enabled plugins")
            activated_plugins = check_named(status.checks, "activated plugins")
            runtime_loaded_plugins = check_named(status.checks, "runtime-loaded plugins")
            declared_capabilities = check_named(status.checks, "declared capabilities")
            active_providers = check_named(status.checks, "active capability providers")

        self.assertTrue(status.healthy)
        self.assertEqual(source_manifests.state, StatusState.PASS)
        self.assertEqual(source_manifests.detail, "1 discovered, 0 invalid, 0 conflicts")
        self.assertEqual(installed_plugins.detail, "0 installed")
        self.assertEqual(enabled_plugins.detail, "0 enabled")
        self.assertEqual(activated_plugins.detail, "0 activated")
        self.assertEqual(runtime_loaded_plugins.detail, "0 runtime loaded")
        self.assertEqual(declared_capabilities.detail, "1 declared (1 provides, 0 requires)")
        self.assertEqual(active_providers.detail, "0 active providers")

    def test_invalid_explicit_plugin_source_manifest_makes_status_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "broken.plugin" / "plugin.json"
            manifest_path.parent.mkdir(parents=True)
            manifest_path.write_text("[]", encoding="utf-8")

            status = local_kernel_status(app_home, plugin_source_roots=[plugin_source_root])
            source_manifests = check_named(status.checks, "source plugin manifests")

        self.assertFalse(status.healthy)
        self.assertEqual(source_manifests.state, StatusState.FAIL)
        self.assertEqual(source_manifests.detail, "0 discovered, 1 invalid, 0 conflicts")

    def test_status_reports_durable_installed_and_enabled_plugin_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                installed = store.install(
                    plugin_id="ai.branespace.fixture.installed",
                    name="Installed Plugin",
                    version="0.1.0",
                    source_root="/fixture/plugins",
                    manifest_path="/fixture/plugins/installed/plugin.json",
                )
                enabled = store.install(
                    plugin_id="ai.branespace.fixture.enabled",
                    name="Enabled Plugin",
                    version="0.1.0",
                    source_root="/fixture/plugins",
                    manifest_path="/fixture/plugins/enabled/plugin.json",
                )
                store.update_state(plugin_id=enabled.plugin_id, state=PluginLifecycleState.ENABLED)

            status = local_kernel_status(app_home)
            installed_plugins = check_named(status.checks, "installed plugins")
            enabled_plugins = check_named(status.checks, "enabled plugins")

        self.assertEqual(installed.state, PluginLifecycleState.INSTALLED)
        self.assertEqual(installed_plugins.state, StatusState.PASS)
        self.assertEqual(installed_plugins.detail, "2 installed")
        self.assertEqual(enabled_plugins.state, StatusState.PASS)
        self.assertEqual(enabled_plugins.detail, "1 enabled")

    def test_invalid_plugin_lifecycle_row_makes_status_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO plugin_lifecycle (
                        plugin_id,
                        name,
                        version,
                        state,
                        source_root,
                        manifest_path
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "INVALID",
                        "Invalid Plugin",
                        "0.1.0",
                        "installed",
                        "/fixture/plugins",
                        "/fixture/plugins/invalid/plugin.json",
                    ),
                )

            status = local_kernel_status(app_home)
            installed_plugins = check_named(status.checks, "installed plugins")
            enabled_plugins = check_named(status.checks, "enabled plugins")

        self.assertFalse(status.healthy)
        self.assertEqual(installed_plugins.state, StatusState.FAIL)
        self.assertIn("registry invalid", installed_plugins.detail)
        self.assertEqual(enabled_plugins.state, StatusState.FAIL)
        self.assertIn("registry invalid", enabled_plugins.detail)


def check_named(checks, name: str):
    for check in checks:
        if check.name == name:
            return check
    raise AssertionError(f"status check not found: {name}")


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": {},
                "capabilities": {
                    "provides": [
                        {
                            "name": name,
                            "risk_class": "low",
                        }
                        for name in provides
                    ],
                    "requires": list(requires),
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "permissions": [],
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
