from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.permissions import (
    inspect_system_permission_gate_promptability,
)
from branespace.app.services.permissions.commands import grant_permission
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_capability_admission_inspection import (
    HIGH_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_local_http_capability_invocations import (
    assert_no_permission_prompt_events,
    capability_invocation_trace_events,
    command_idempotency_rows,
    event_types,
)


class PermissionPromptabilityInspectionTests(unittest.TestCase):
    def test_permission_gate_before_grant_is_promptable_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            before_event_types = event_types(app_home)
            before_grant_rows = permission_grant_rows(app_home)
            before_lifecycle_rows = plugin_lifecycle_rows(app_home)

            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.source_surface, "local_http")
            self.assertEqual(
                result.diagnostic_source,
                "local_http_capability_invocation_preflight",
            )
            self.assertEqual(result.caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(result.capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertIsNone(result.requested_provider_id)
            self.assertEqual(result.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
            self.assertEqual(
                result.selected_provider_plugin_id,
                PERMISSION_GATE_PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(result.selected_capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(result.selected_risk_class, "high")
            self.assertEqual(result.preflight_state, "admission_denied")
            self.assertEqual(result.preflight_reason, HIGH_RISK_REASON)
            self.assertEqual(result.admission_state, "denied")
            self.assertEqual(result.admission_reason, HIGH_RISK_REASON)
            self.assertFalse(result.permission_allowed)
            self.assertEqual(result.permission_reason, HIGH_RISK_REASON)
            self.assertTrue(result.caller_active)
            self.assertTrue(result.caller_declares_capability)
            self.assertFalse(result.handler_ready)
            self.assertEqual(result.effective_grant_state, "absent")
            self.assertEqual(result.promptability, "promptable")
            self.assertEqual(
                result.promptability_reason,
                "permission grant required for selected high-risk provider",
            )
            self.assertEqual(result.missing_subject_facts, ())
            self.assertIsNone(result.database_error)
            self.assertIsNone(result.grant_read_error)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
            self.assertEqual(plugin_lifecycle_rows(app_home), before_lifecycle_rows)
            assert_no_permission_prompt_events(self, after_event_types)

    def test_explicit_runtime_snapshot_bypasses_runtime_loading(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            runtime_snapshot = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            with patch(
                "branespace.app.services.capability_admissions.queries."
                "load_plugin_runtime_providers",
                side_effect=AssertionError("runtime loader must not be called"),
            ):
                result = inspect_system_permission_gate_promptability(
                    home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    runtime_loading_result=runtime_snapshot,
                )

        self.assertEqual(result.promptability, "promptable")
        self.assertEqual(result.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)

    def test_permission_gate_after_grant_is_not_promptable_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            grant_permission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            before_event_types = event_types(app_home)
            before_grant_rows = permission_grant_rows(app_home)
            before_lifecycle_rows = plugin_lifecycle_rows(app_home)

            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.effective_grant_state, "active")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "permission already admitted")
            self.assertEqual(result.preflight_state, "ready")
            self.assertEqual(result.admission_state, "admitted")
            self.assertTrue(result.permission_allowed)
            self.assertTrue(result.handler_ready)
            self.assertEqual(event_types(app_home), before_event_types)
            self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
            self.assertEqual(plugin_lifecycle_rows(app_home), before_lifecycle_rows)

    def test_permission_gate_after_revoke_is_promptable_revoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            grant_and_revoke_permission_gate(app_home)
            before_event_types = event_types(app_home)
            before_grant_rows = permission_grant_rows(app_home)
            before_lifecycle_rows = plugin_lifecycle_rows(app_home)

            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.effective_grant_state, "revoked")
            self.assertEqual(result.promptability, "promptable")
            self.assertEqual(result.preflight_state, "admission_denied")
            self.assertEqual(result.admission_state, "denied")
            self.assertFalse(result.permission_allowed)
            self.assertEqual(event_types(app_home), before_event_types)
            self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
            self.assertEqual(plugin_lifecycle_rows(app_home), before_lifecycle_rows)
            assert_no_permission_prompt_events(self, event_types(app_home))

    def test_missing_database_is_not_promptable_without_initializing_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "diagnostic unavailable")
            self.assertEqual(result.effective_grant_state, "unavailable")
            self.assertEqual(result.database_error, "database missing")
            self.assertFalse(database_path(app_home).exists())

    def test_permission_grant_read_error_is_diagnostic_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute("DROP TABLE permission_grants")
                connection.commit()
            before_event_types = event_types(app_home)

            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "diagnostic unavailable")
            self.assertEqual(result.effective_grant_state, "unavailable")
            self.assertIsNotNone(result.grant_read_error)
            self.assertIn("permission_grants", result.grant_read_error)
            self.assertIsNone(result.database_error)
            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            assert_no_permission_prompt_events(self, after_event_types)

    def test_source_only_plugins_are_not_promptable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            before_event_types = event_types(app_home)
            before_grant_rows = permission_grant_rows(app_home)
            before_lifecycle_rows = plugin_lifecycle_rows(app_home)

            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "selected provider metadata unavailable")
            self.assertEqual(result.effective_grant_state, "unknown")
            self.assertIn("selected_provider_id", result.missing_subject_facts)
            self.assertIn("selected_risk_class", result.missing_subject_facts)
            self.assertFalse(result.caller_active)
            self.assertFalse(result.caller_declares_capability)
            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
            self.assertEqual(plugin_lifecycle_rows(app_home), before_lifecycle_rows)
            assert_no_permission_prompt_events(self, after_event_types)


def permission_grant_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT
                caller_plugin_id,
                capability_name,
                risk_class,
                granted_by,
                granted_at,
                status,
                revoked_by,
                revoked_at
            FROM permission_grants
            ORDER BY caller_plugin_id, capability_name, risk_class
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


def plugin_lifecycle_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT
                plugin_id,
                name,
                version,
                state,
                source_root,
                manifest_path,
                installed_at,
                updated_at
            FROM plugin_lifecycle
            ORDER BY plugin_id
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


if __name__ == "__main__":
    unittest.main()
