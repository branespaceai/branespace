from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.governance.permissions.decision_queries import (
    inspect_permission_decision,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.kernel.domain.governance.permissions import (
    PermissionValidationError,
)
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    HIGH_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    activate_probe,
    broken_runtime_home,
    event_types,
    grant_and_revoke_permission_gate,
    high_risk_inputs,
    initialized_permission_gate_home,
    single_probe_home,
)
from tests.support.plugins.lifecycle import initialized_home

NO_PROVIDER_REASON = "capability has no registered provider."
UNKNOWN_CALLER_REASON = "caller plugin is not registered."
UNDECLARED_CALLER_REASON = "caller plugin did not declare required capability."
AMBIGUOUS_PROVIDER_REASON = "capability has multiple registered providers."


def inspect_probe(home: Path, **changes):
    inputs = dict(
        home=home,
        caller_plugin_id=CALLER_PLUGIN_ID,
        capability_name=CAPABILITY_NAME,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
    )
    return inspect_permission_decision(**(inputs | changes))


class PermissionDecisionInspectionTests(unittest.TestCase):
    def test_invalid_caller_plugin_id_rejects_before_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionValidationError,
                "caller_plugin_id must not be empty or padded.",
            ):
                inspect_probe(app_home, caller_plugin_id=" padded ")

            self.assertFalse(app_home.exists())

    def test_missing_database_reports_unavailable_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_probe(app_home)

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.database_error, "Permission persistence is unavailable.")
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

    def test_active_caller_without_declared_requirement_denies(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = single_probe_home(Path(tmpdir), PROVIDER_PLUGIN_ID)

            result = inspect_probe(app_home, caller_plugin_id=PROVIDER_PLUGIN_ID)

            self.assertTrue(result.decision_available)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, UNDECLARED_CALLER_REASON)
            self.assertTrue(result.caller_active)
            self.assertFalse(result.caller_declares_capability)

    def test_permission_gate_probe_denies_after_revoked_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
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

    def test_two_high_risk_providers_deny_as_ambiguous(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            inputs = high_risk_inputs(initialized_home(Path(tmpdir)), second_provider=True)
            result = inspect_permission_decision(**inputs)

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
            app_home, plugin_source_root = broken_runtime_home(Path(tmpdir))

            result = inspect_probe(app_home, plugin_source_roots=(plugin_source_root,))

            self.assertFalse(result.decision_available)
            self.assertIsNone(result.allowed)
            self.assertIsNone(result.reason)
            self.assertIsNone(result.database_error)
            self.assertIsNone(result.runtime_lifecycle_error)
            self.assertIsNone(result.runtime_activation_error)
            self.assertEqual(result.runtime_failed_import_count, 1)
            self.assertEqual(result.runtime_failed_entrypoint_count, 0)
            self.assertEqual(result.runtime_failed_provider_validation_count, 0)

    def test_inspection_preserves_default_rollback_sqlite_file_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = activate_probe(initialized_home(Path(tmpdir)))
            db_path = database_path(app_home)
            remove_sqlite_journal_sidecars(db_path)
            before_stat = db_stat_snapshot(db_path)
            before_sidecars = sqlite_journal_sidecar_snapshot(db_path)

            result = inspect_probe(app_home)

            self.assertTrue(result.allowed)
            self.assertEqual(db_stat_snapshot(db_path), before_stat)
            self.assertEqual(sqlite_journal_sidecar_snapshot(db_path), before_sidecars)

    def test_inspection_does_not_trigger_runtime_observations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = single_probe_home(Path(tmpdir), RUNTIME_PROBE_PLUGIN_ID)

            inspect_probe(app_home)

            self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))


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
