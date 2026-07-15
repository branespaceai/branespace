from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.permissions.commands import grant_permission
from branespace.app.services.permissions.decision_queries import (
    inspect_permission_decision,
)
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.app.services.plugins.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.permissions import PermissionValidationError, RiskClass
from branespace.kernel.services.permissions.grants import PermissionGrantService

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"

PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CAPABILITY_NAME = "system.provider_probe.observe"
PERMISSION_GATE_PROVIDER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe"
PERMISSION_GATE_PROVIDER_ID = "ai.branespace.system.permission_gate_probe.default"
PERMISSION_GATE_CALLER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe_caller"
PERMISSION_GATE_CAPABILITY_NAME = "system.permission_gate_probe.observe"

HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.high_provider"
HIGH_CALLER_PLUGIN_ID = "ai.branespace.fixture.high_caller"
SECOND_HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.second_high_provider"
BROKEN_RUNTIME_PLUGIN_ID = "ai.branespace.fixture.broken_runtime"
HIGH_CAPABILITY_NAME = "fixture.high.observe"
HIGH_PROVIDER_ID = "ai.branespace.fixture.high_provider.default"
SECOND_HIGH_PROVIDER_ID = "ai.branespace.fixture.second_high_provider.default"

RUNTIME_PROBE_PLUGIN_ID = "ai.branespace.system.runtime_probe"
RUNTIME_OBSERVATION_EVENT_TYPE = "kernel.plugin.runtime.observation.recorded"

LOW_RISK_REASON = "declared low-risk capability allowed."
NO_PROVIDER_REASON = "capability has no registered provider."
UNKNOWN_CALLER_REASON = "caller plugin is not registered."
UNDECLARED_CALLER_REASON = "caller plugin did not declare required capability."
AMBIGUOUS_PROVIDER_REASON = "capability has multiple registered providers."
GRANT_MATCHED_REASON = "explicit grant matched."
HIGH_RISK_REASON = "risk class high requires an explicit grant."


class PermissionDecisionInspectionTests(unittest.TestCase):
    def test_invalid_caller_plugin_id_rejects_before_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionValidationError,
                "caller_plugin_id must not be empty or padded.",
            ):
                inspect_permission_decision(
                    home=app_home,
                    caller_plugin_id=" padded ",
                    capability_name=CAPABILITY_NAME,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(app_home.exists())

    def test_invalid_capability_name_rejects_before_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionValidationError,
                "capability_name must not be empty or padded.",
            ):
                inspect_permission_decision(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=" padded ",
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(app_home.exists())

    def test_missing_database_reports_unavailable_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.database_error, "database missing")
            self.assertIsNone(result.runtime_lifecycle_error)
            self.assertIsNone(result.runtime_activation_error)
            self.assertEqual(result.source_error_count, 0)
            self.assertEqual(result.source_conflict_count, 0)
            self.assertEqual(result.caller_plugin_id, CALLER_PLUGIN_ID)
            self.assertEqual(result.capability_name, CAPABILITY_NAME)
            self.assertFalse(result.decision_available)
            self.assertIsNone(result.allowed)
            self.assertIsNone(result.reason)
            self.assertEqual(result.provider_status, "none")
            self.assertEqual(result.provider_count, 0)
            self.assertIsNone(result.provider_id)
            self.assertIsNone(result.provider_plugin_id)
            self.assertIsNone(result.risk_class)
            self.assertFalse(result.caller_active)
            self.assertFalse(result.caller_declares_capability)
            self.assertFalse(database_path(result.app_home).exists())

    def test_initialized_home_with_no_active_provider_denies(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.decision_available)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, NO_PROVIDER_REASON)
            self.assertEqual(result.provider_status, "none")
            self.assertEqual(result.provider_count, 0)
            self.assertIsNone(result.provider_id)
            self.assertIsNone(result.provider_plugin_id)
            self.assertIsNone(result.risk_class)
            self.assertFalse(result.caller_active)
            self.assertFalse(result.caller_declares_capability)

    def test_provider_active_but_caller_inactive_denies_with_provider_descriptor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.decision_available)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, UNKNOWN_CALLER_REASON)
            self.assertEqual(result.provider_status, "unambiguous")
            self.assertEqual(result.provider_count, 1)
            self.assertEqual(result.provider_id, PROVIDER_ID)
            self.assertEqual(result.provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(result.risk_class, "low")
            self.assertFalse(result.caller_active)
            self.assertFalse(result.caller_declares_capability)

    def test_provider_and_caller_active_allow_low_risk_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.decision_available)
            self.assertTrue(result.allowed)
            self.assertEqual(result.reason, LOW_RISK_REASON)
            self.assertEqual(result.provider_status, "unambiguous")
            self.assertEqual(result.provider_count, 1)
            self.assertEqual(result.provider_id, PROVIDER_ID)
            self.assertEqual(result.provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(result.risk_class, "low")
            self.assertTrue(result.caller_active)
            self.assertTrue(result.caller_declares_capability)

    def test_explicit_runtime_snapshot_bypasses_runtime_loading(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            runtime_snapshot = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            with patch(
                "branespace.app.services.permissions.decision_queries."
                "load_plugin_runtime_providers",
                side_effect=AssertionError("runtime loader must not be called"),
            ):
                result = inspect_permission_decision(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    runtime_loading_result=runtime_snapshot,
                )

        self.assertTrue(result.allowed)
        self.assertEqual(result.provider_id, PROVIDER_ID)

    def test_active_caller_without_declared_requirement_denies(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=PROVIDER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.decision_available)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, UNDECLARED_CALLER_REASON)
            self.assertTrue(result.caller_active)
            self.assertFalse(result.caller_declares_capability)

    def test_high_risk_fixture_denies_without_grant_then_allows_after_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            denied = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(denied.decision_available)
            self.assertFalse(denied.allowed)
            self.assertEqual(denied.reason, HIGH_RISK_REASON)
            self.assertEqual(denied.provider_status, "unambiguous")
            self.assertEqual(denied.provider_count, 1)
            self.assertEqual(denied.provider_id, HIGH_PROVIDER_ID)
            self.assertEqual(denied.provider_plugin_id, HIGH_PROVIDER_PLUGIN_ID)
            self.assertEqual(denied.risk_class, "high")
            self.assertTrue(denied.caller_active)
            self.assertTrue(denied.caller_declares_capability)

            grant_permission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            allowed = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(allowed.decision_available)
            self.assertTrue(allowed.allowed)
            self.assertEqual(allowed.reason, GRANT_MATCHED_REASON)

    def test_permission_gate_probe_denies_after_revoked_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            grant_and_revoke_permission_gate(app_home)

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.decision_available)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, HIGH_RISK_REASON)
            self.assertEqual(result.provider_status, "unambiguous")
            self.assertEqual(result.provider_count, 1)
            self.assertEqual(result.provider_id, PERMISSION_GATE_PROVIDER_ID)
            self.assertEqual(result.provider_plugin_id, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            self.assertEqual(result.risk_class, "high")
            self.assertTrue(result.caller_active)
            self.assertTrue(result.caller_declares_capability)

    def test_inspection_reads_committed_grants_with_open_writer_without_sidecars(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)
            db_path = database_path(app_home)
            remove_sqlite_journal_sidecars(db_path)

            with closing(connect_database(db_path)) as connection:
                SQLitePermissionGrantStore(connection).grant(
                    caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                    capability_name=HIGH_CAPABILITY_NAME,
                    risk_class=RiskClass.HIGH,
                    granted_by=None,
                )
                journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
                before_sidecars = sqlite_journal_sidecar_snapshot(db_path)

                self.assertEqual(journal_mode.lower(), "delete")
                self.assertFalse(any(exists for _, exists, _ in before_sidecars))

                result = inspect_permission_decision(
                    home=app_home,
                    caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                    capability_name=HIGH_CAPABILITY_NAME,
                    plugin_source_roots=(plugin_source_root,),
                )

                self.assertTrue(result.allowed)
                self.assertEqual(result.reason, GRANT_MATCHED_REASON)
                self.assertEqual(sqlite_journal_sidecar_snapshot(db_path), before_sidecars)

    def test_wrong_risk_grant_does_not_allow_high_risk_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)
            grant_permission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                risk_class="low",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.decision_available)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, HIGH_RISK_REASON)
            self.assertEqual(result.risk_class, "high")

    def test_two_high_risk_providers_deny_as_ambiguous(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_provider_fixture(
                plugin_source_root,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                SECOND_HIGH_PROVIDER_ID,
            )
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.decision_available)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, AMBIGUOUS_PROVIDER_REASON)
            self.assertEqual(result.provider_status, "ambiguous")
            self.assertEqual(result.provider_count, 2)
            self.assertIsNone(result.provider_id)
            self.assertIsNone(result.provider_plugin_id)
            self.assertIsNone(result.risk_class)

    def test_runtime_import_failure_reports_unavailable_without_broker_denial(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_broken_runtime_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                BROKEN_RUNTIME_PLUGIN_ID,
                plugin_source_root,
            )

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(result.decision_available)
            self.assertIsNone(result.allowed)
            self.assertIsNone(result.reason)
            self.assertIsNone(result.database_error)
            self.assertIsNone(result.runtime_lifecycle_error)
            self.assertIsNone(result.runtime_activation_error)
            self.assertEqual(result.runtime_failed_import_count, 1)
            self.assertEqual(result.runtime_failed_entrypoint_count, 0)
            self.assertEqual(result.runtime_failed_provider_validation_count, 0)

    def test_inspection_appends_no_events_and_changes_no_lifecycle_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_events = event_types(app_home)
            before_lifecycle = lifecycle_states(app_home)

            inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_lifecycle)

    def test_inspection_preserves_default_rollback_sqlite_file_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            db_path = database_path(app_home)
            remove_sqlite_journal_sidecars(db_path)
            before_stat = db_stat_snapshot(db_path)
            before_sidecars = sqlite_journal_sidecar_snapshot(db_path)

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.allowed)
            self.assertEqual(db_stat_snapshot(db_path), before_stat)
            self.assertEqual(sqlite_journal_sidecar_snapshot(db_path), before_sidecars)

    def test_inspection_does_not_trigger_runtime_observations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)

            inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def install_enable_activate_plugin(
    app_home: Path,
    plugin_id: str,
    plugin_source_root: Path = PLUGIN_SOURCE_ROOT,
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(plugin_source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(plugin_source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def grant_and_revoke_permission_gate(app_home: Path) -> None:
    grant_permission(
        home=app_home,
        caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
        capability_name=PERMISSION_GATE_CAPABILITY_NAME,
        risk_class="high",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    with closing(connect_database(database_path(app_home))) as connection:
        service = PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        service.revoke(
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            actor_id="revoke-user",
        )


def write_provider_fixture(source_root: Path, plugin_id: str, provider_id: str) -> Path:
    module_name = plugin_id.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    plugin_dir.mkdir(parents=True)
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[{"name": HIGH_CAPABILITY_NAME, "risk_class": "high"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={provider_id!r},",
                f"        capability_name={HIGH_CAPABILITY_NAME!r},",
                "        risk_class='high',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_caller_fixture(source_root: Path) -> Path:
    module_name = HIGH_CALLER_PLUGIN_ID.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    plugin_dir.mkdir(parents=True)
    write_manifest(
        plugin_dir,
        plugin_id=HIGH_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[HIGH_CAPABILITY_NAME],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_broken_runtime_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "broken_runtime"
    plugin_dir.mkdir(parents=True)
    write_manifest(
        plugin_dir,
        plugin_id=BROKEN_RUNTIME_PLUGIN_ID,
        entrypoint="missing_runtime:register",
        provides=[{"name": CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    return plugin_dir / "plugin.json"


def write_manifest(
    plugin_dir: Path,
    *,
    plugin_id: str,
    entrypoint: str,
    provides: list[dict[str, str]],
    requires: list[str],
) -> None:
    manifest = {
        "id": plugin_id,
        "name": plugin_id.rsplit(".", 1)[-1].replace("_", " ").title(),
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {"python": entrypoint},
        "capabilities": {
            "provides": provides,
            "requires": requires,
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )


def event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


def lifecycle_states(app_home: Path) -> tuple[tuple[str, str], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            (record.plugin_id, record.state.value)
            for record in SQLitePluginLifecycleStore(connection).list_records()
        )


def remove_sqlite_journal_sidecars(db_path: Path) -> None:
    for path in sqlite_journal_sidecar_paths(db_path):
        path.unlink(missing_ok=True)


def sqlite_journal_sidecar_paths(db_path: Path) -> tuple[Path, ...]:
    return tuple(
        db_path.with_name(db_path.name + suffix) for suffix in ("-journal", "-wal", "-shm")
    )


def sqlite_journal_sidecar_snapshot(
    db_path: Path,
) -> tuple[tuple[str, bool, int | None], ...]:
    return tuple(
        (path.name, path.exists(), path.stat().st_size if path.exists() else None)
        for path in sqlite_journal_sidecar_paths(db_path)
    )


def db_stat_snapshot(db_path: Path) -> tuple[int, int]:
    stat = db_path.stat()
    return stat.st_size, stat.st_mtime_ns


if __name__ == "__main__":
    unittest.main()
