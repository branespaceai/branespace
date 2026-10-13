from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from json import dumps
from pathlib import Path

from branespace.app.runtime.inspection.status import local_kernel_status
from branespace.app.runtime.storage.selection import initialize_selected_core as initialize_database
from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin
from branespace.app.services.extensions.runtime import (
    ActiveProviderInspectionResult,
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    Migration,
    connect_database,
    database_path,
    run_migrations,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.status import StatusState
from branespace.kernel.services.permissions.grants import PermissionGrantService


class LocalNodeStatusProbeTests(unittest.TestCase):
    def test_retired_kernel_migration_history_makes_status_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            retired_migration = Migration(
                version="9000",
                name="events",
                sql="SELECT 1;",
            )

            with closing(connect_database(database_path(app_home))) as connection:
                run_migrations(connection, [retired_migration])

            status = local_kernel_status(app_home)
            migrations = check_named(status.checks, "migrations")

        self.assertFalse(status.healthy)
        self.assertEqual(migrations.state, StatusState.FAIL)
        self.assertIn("selected Core storage unavailable", migrations.detail)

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
        self.assertIn("selected Core storage unavailable", migrations.detail)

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
            root = Path(tmpdir).resolve()
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
                provides=("fixture.echo",),
                brane_types=("fixture.conversation",),
                relation_types=("fixture.references",),
                event_types=("fixture.message.created",),
                projections=("fixture.conversation.list",),
                streams=("fixture.tokens",),
                settings_schema={"type": "object"},
            )

            status = local_kernel_status(app_home, plugin_source_roots=[plugin_source_root])
            source_manifests = check_named(status.checks, "source plugin manifests")
            installed_plugins = check_named(status.checks, "installed plugins")
            enabled_plugins = check_named(status.checks, "enabled plugins")
            activated_plugins = check_named(status.checks, "activated plugins")
            runtime_loaded_plugins = check_named(status.checks, "runtime-loaded plugins")
            declared_capabilities = check_named(status.checks, "declared capabilities")
            declared_contracts = check_named(status.checks, "declared plugin contracts")
            declared_settings_schemas = check_named(
                status.checks,
                "declared settings schemas",
            )
            active_providers = check_named(status.checks, "active capability providers")

        self.assertTrue(status.healthy)
        self.assertEqual(source_manifests.state, StatusState.PASS)
        self.assertEqual(source_manifests.detail, "1 discovered, 0 invalid, 0 conflicts")
        self.assertEqual(installed_plugins.detail, "0 installed")
        self.assertEqual(enabled_plugins.detail, "0 enabled")
        self.assertEqual(activated_plugins.detail, "0 activated")
        self.assertEqual(runtime_loaded_plugins.detail, "0 runtime loaded")
        self.assertEqual(declared_capabilities.detail, "1 declared (1 provides, 0 requires)")
        self.assertEqual(
            declared_contracts.detail,
            "5 declared (1 brane type, 1 relation type, 1 event type, 1 projection, 1 stream)",
        )
        self.assertEqual(declared_settings_schemas.detail, "1 declared")
        self.assertEqual(active_providers.detail, "0 active providers")

    def test_status_reports_runtime_loading_snapshot_counts(self) -> None:
        runtime_inspection = PluginRuntimeInspectionResult(
            source_roots=(),
            source_error_count=0,
            source_conflict_count=0,
            lifecycle_error=None,
            activation_error=None,
            plugin_results=(
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.loaded",
                    state=PluginRuntimeLoadState.LOADED,
                    detail="runtime loaded",
                    provider_ids=("fixture.chat.default",),
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.source_only",
                    state=PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                    detail="plugin is not currently activated",
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.invalid_provider",
                    state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                    detail="provider invalid",
                ),
            ),
            loaded_plugin_count=1,
            skipped_not_activated_count=1,
            skipped_no_runtime_entrypoint_count=0,
            failed_import_count=0,
            failed_entrypoint_count=0,
            failed_provider_validation_count=1,
            active_provider_count=2,
            active_providers=(
                ActiveProviderInspectionResult(
                    provider_id="fixture.browser.default",
                    provider_plugin_id="ai.branespace.fixture.browser",
                    capability_name="browser.navigate",
                    risk_class="high",
                ),
                ActiveProviderInspectionResult(
                    provider_id="fixture.chat.default",
                    provider_plugin_id="ai.branespace.fixture.loaded",
                    capability_name="model.chat.infer",
                    risk_class="medium",
                ),
            ),
            app_lifecycle_hook_count=0,
            app_lifecycle_hooks=(),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            status = local_kernel_status(
                app_home,
                runtime_inspection=runtime_inspection,
            )
            runtime_loaded_plugins = check_named(status.checks, "runtime-loaded plugins")
            active_providers = check_named(status.checks, "active capability providers")

        self.assertTrue(status.healthy)
        self.assertEqual(runtime_loaded_plugins.state, StatusState.PASS)
        self.assertEqual(
            runtime_loaded_plugins.detail,
            "1 loaded, "
            "1 skipped not activated, "
            "0 skipped no runtime entrypoint, "
            "0 failed import, "
            "0 failed entrypoint, "
            "1 failed provider validation",
        )
        self.assertEqual(active_providers.state, StatusState.PASS)
        self.assertEqual(active_providers.detail, "2 active providers")

    def test_invalid_explicit_plugin_source_manifest_makes_status_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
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

    def test_status_reports_durable_permission_grant_count_without_preflight_coupling(
        self,
    ) -> None:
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

            status = local_kernel_status(app_home)
            permission_grants = check_named(status.checks, "permission grants")
            activation_preflight = check_named(status.checks, "activation preflight")
            active_providers = check_named(status.checks, "active capability providers")
            check_names = [check.name for check in status.checks]

        self.assertTrue(status.healthy)
        self.assertEqual(permission_grants.state, StatusState.PASS)
        self.assertEqual(permission_grants.detail, "2 active grants")
        self.assertEqual(activation_preflight.detail, "0 eligible, 0 blocked")
        self.assertEqual(active_providers.detail, "0 active providers")
        self.assertLess(
            check_names.index("enabled plugins"),
            check_names.index("permission grants"),
        )
        self.assertLess(
            check_names.index("permission grants"),
            check_names.index("activation preflight"),
        )

    def test_permission_grant_status_counts_revoked_rows_separately(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            revoke_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )

            status = local_kernel_status(app_home=app_home)

        permission_grants = check_named(status.checks, "permission grants")
        self.assertEqual(permission_grants.state.value, "pass")
        self.assertEqual(permission_grants.detail, "0 active of 1 total grants")

    def test_activation_preflight_passes_when_no_plugins_are_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            status = local_kernel_status(app_home)
            activation_preflight = check_named(status.checks, "activation preflight")
            check_names = [check.name for check in status.checks]

        self.assertTrue(status.healthy)
        self.assertEqual(activation_preflight.state, StatusState.PASS)
        self.assertEqual(activation_preflight.detail, "0 eligible, 0 blocked")
        self.assertLess(
            check_names.index("enabled plugins"),
            check_names.index("activation preflight"),
        )
        self.assertLess(
            check_names.index("activation preflight"),
            check_names.index("activated plugins"),
        )

    def test_activation_preflight_reports_eligible_enabled_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            plugin_id = "ai.branespace.fixture.enabled"
            manifest_path = plugin_source_root / "fixture.enabled" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                entrypoints={"python": "fixture_runtime:Plugin"},
            )

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                store.install(
                    plugin_id=plugin_id,
                    name="Enabled Plugin",
                    version="0.1.0",
                    source_root=str(plugin_source_root),
                    manifest_path=str(manifest_path),
                )
                store.update_state(plugin_id=plugin_id, state=PluginLifecycleState.ENABLED)

            status = local_kernel_status(app_home, plugin_source_roots=[plugin_source_root])
            activation_preflight = check_named(status.checks, "activation preflight")
            active_providers = check_named(status.checks, "active capability providers")

        self.assertTrue(status.healthy)
        self.assertEqual(activation_preflight.state, StatusState.PASS)
        self.assertEqual(activation_preflight.detail, "1 eligible, 0 blocked")
        self.assertEqual(active_providers.detail, "0 active providers")

    def test_status_reports_activated_plugins_from_matching_activation_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            plugin_id = "ai.branespace.fixture.enabled"
            manifest_path = plugin_source_root / "fixture.enabled" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                entrypoints={"python": "fixture_runtime:Plugin"},
            )

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                store.install(
                    plugin_id=plugin_id,
                    name="Enabled Plugin",
                    version="0.1.0",
                    source_root=str(plugin_source_root),
                    manifest_path=str(manifest_path),
                )
                store.update_state(plugin_id=plugin_id, state=PluginLifecycleState.ENABLED)

            activate_plugin(
                home=app_home,
                plugin_id=plugin_id,
                plugin_source_roots=[plugin_source_root],
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            status = local_kernel_status(app_home, plugin_source_roots=[plugin_source_root])
            activated_plugins = check_named(status.checks, "activated plugins")
            runtime_loaded_plugins = check_named(status.checks, "runtime-loaded plugins")

        self.assertEqual(activated_plugins.state, StatusState.PASS)
        self.assertEqual(activated_plugins.detail, "1 activated")
        self.assertEqual(runtime_loaded_plugins.detail, "0 runtime loaded")

    def test_status_reports_malformed_activation_events_as_registry_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            plugin_id = "ai.branespace.fixture.enabled"
            manifest_path = plugin_source_root / "fixture.enabled" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                entrypoints={"python": "fixture_runtime:Plugin"},
            )

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                store.install(
                    plugin_id=plugin_id,
                    name="Enabled Plugin",
                    version="0.1.0",
                    source_root=str(plugin_source_root),
                    manifest_path=str(manifest_path),
                )
                store.update_state(plugin_id=plugin_id, state=PluginLifecycleState.ENABLED)
                SQLiteEventStore(connection).append(
                    event_type="kernel.plugin.activation.succeeded",
                    actor_id=None,
                    source="kernel.plugins",
                    payload={"plugin_id": plugin_id},
                )

            status = local_kernel_status(app_home, plugin_source_roots=[plugin_source_root])
            activated_plugins = check_named(status.checks, "activated plugins")
            runtime_loaded_plugins = check_named(status.checks, "runtime-loaded plugins")

        self.assertFalse(status.healthy)
        self.assertEqual(activated_plugins.state, StatusState.FAIL)
        self.assertIn("selected storage unavailable", activated_plugins.detail)
        self.assertEqual(runtime_loaded_plugins.detail, "0 runtime loaded")

    def test_activation_preflight_blocks_enabled_plugin_without_activation_entrypoint(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            plugin_id = "ai.branespace.fixture.blocked"
            manifest_path = plugin_source_root / "fixture.blocked" / "plugin.json"
            write_manifest(manifest_path, plugin_id=plugin_id, entrypoints={})

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                store.install(
                    plugin_id=plugin_id,
                    name="Blocked Plugin",
                    version="0.1.0",
                    source_root=str(plugin_source_root),
                    manifest_path=str(manifest_path),
                )
                store.update_state(plugin_id=plugin_id, state=PluginLifecycleState.ENABLED)

            status = local_kernel_status(app_home, plugin_source_roots=[plugin_source_root])
            activation_preflight = check_named(status.checks, "activation preflight")
            activated_plugins = check_named(status.checks, "activated plugins")
            runtime_loaded_plugins = check_named(status.checks, "runtime-loaded plugins")

        self.assertFalse(status.healthy)
        self.assertEqual(activation_preflight.state, StatusState.FAIL)
        self.assertEqual(activation_preflight.detail, "0 eligible, 1 blocked")
        self.assertEqual(activated_plugins.detail, "0 activated")
        self.assertEqual(runtime_loaded_plugins.detail, "0 runtime loaded")

    def test_activation_preflight_blocks_enabled_plugin_with_source_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            plugin_id = "ai.branespace.fixture.conflicted"
            manifest_path = plugin_source_root / "fixture.conflicted-a" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            write_manifest(
                plugin_source_root / "fixture.conflicted-b" / "plugin.json",
                plugin_id=plugin_id,
                entrypoints={"python": "fixture_runtime:Plugin"},
            )

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                store.install(
                    plugin_id=plugin_id,
                    name="Conflicted Plugin",
                    version="0.1.0",
                    source_root=str(plugin_source_root),
                    manifest_path=str(manifest_path),
                )
                store.update_state(plugin_id=plugin_id, state=PluginLifecycleState.ENABLED)

            status = local_kernel_status(app_home, plugin_source_roots=[plugin_source_root])
            source_manifests = check_named(status.checks, "source plugin manifests")
            activation_preflight = check_named(status.checks, "activation preflight")

        self.assertFalse(status.healthy)
        self.assertEqual(source_manifests.detail, "0 discovered, 0 invalid, 1 conflicts")
        self.assertEqual(activation_preflight.state, StatusState.FAIL)
        self.assertEqual(activation_preflight.detail, "0 eligible, 1 blocked")

    def test_activation_preflight_reports_missing_lifecycle_table(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            with closing(connect_database(database_path(app_home))):
                pass

            status = local_kernel_status(app_home)
            activation_preflight = check_named(status.checks, "activation preflight")

        self.assertFalse(status.healthy)
        self.assertEqual(activation_preflight.state, StatusState.FAIL)
        self.assertEqual(activation_preflight.detail, "database unavailable")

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
            activation_preflight = check_named(status.checks, "activation preflight")

        self.assertFalse(status.healthy)
        self.assertEqual(installed_plugins.state, StatusState.FAIL)
        self.assertIn("unavailable", installed_plugins.detail)
        self.assertEqual(enabled_plugins.state, StatusState.FAIL)
        self.assertIn("unavailable", enabled_plugins.detail)
        self.assertEqual(activation_preflight.state, StatusState.FAIL)
        self.assertIn("unavailable", activation_preflight.detail)


def check_named(checks, name: str):
    for check in checks:
        if check.name == name:
            return check
    raise AssertionError(f"status check not found: {name}")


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


def revoke_permission(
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
        ).revoke(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    brane_types: tuple[str, ...] = (),
    relation_types: tuple[str, ...] = (),
    event_types: tuple[str, ...] = (),
    projections: tuple[str, ...] = (),
    streams: tuple[str, ...] = (),
    entrypoints: dict[str, str] | None = None,
    settings_schema: dict[str, object] | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": entrypoints if entrypoints is not None else {},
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
                "brane_types": list(brane_types),
                "relation_types": list(relation_types),
                "event_types": list(event_types),
                "projections": list(projections),
                "streams": list(streams),
                "migrations": [],
                "settings_schema": settings_schema if settings_schema is not None else {},
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
