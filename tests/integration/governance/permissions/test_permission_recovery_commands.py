from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.permissions import (
    inspect_system_permission_gate_promptability,
)
from branespace.app.services.governance.permissions.commands import (
    PermissionGrantCommandOutcomeUnknown,
    grant_permission,
)
from branespace.app.services.governance.permissions.recovery_commands import (
    PermissionRecoveryCommandError,
    PermissionRecoveryCommandOutcomeUnknown,
    recover_system_permission_gate_prompt,
    recover_system_permission_gate_prompt_from_local_http,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from tests.support.capabilities.admission import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    permission_grant_rows,
)
from tests.support.capabilities.local_http import (
    assert_no_permission_prompt_events,
    capability_invocation_trace_events,
    command_idempotency_rows,
    event_types,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home


def initialized_permission_gate_home(tmpdir: str) -> Path:
    app_home = initialized_home(Path(tmpdir))
    install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
    install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
    return app_home


class PermissionRecoveryCommandTests(unittest.TestCase):
    def test_selected_recovery_retains_explicit_provider_for_diagnostics_and_write(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_permission_gate_home(tmpdir)
            provider = select_core_storage(home).conversation_storage()
            with patch(
                "branespace.app.services.governance.permissions.storage.select_core_storage",
                side_effect=AssertionError("unexpected default reselection"),
            ):
                result = recover_system_permission_gate_prompt(
                    home=home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    storage_provider=provider,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            self.assertEqual(result.recovery_state, "recovered")
            self.assertEqual(len(permission_grant_rows(home)), 1)

    def test_recovery_preserves_unknown_grant_outcome_without_retry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_permission_gate_home(tmpdir)
            with (
                patch(
                    "branespace.app.services.governance.permissions.recovery_commands."
                    "_grant_permission_through_lifecycle",
                    side_effect=PermissionGrantCommandOutcomeUnknown("unconfirmed"),
                ) as grant,
                self.assertRaises(PermissionRecoveryCommandOutcomeUnknown),
            ):
                recover_system_permission_gate_prompt(
                    home=home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            self.assertEqual(grant.call_count, 1)
            self.assertEqual(permission_grant_rows(home), ())

    def test_permission_gate_recovery_before_grant_creates_active_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            before_event_types = event_types(app_home)

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            self.assertEqual(result.recovery_state, "recovered")
            self.assertEqual(result.promptability, "promptable")
            self.assertEqual(result.effective_grant_state_before, "absent")
            self.assertEqual(result.caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(result.capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(result.selected_risk_class, "high")
            self.assertEqual(result.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
            self.assertEqual(result.grant_status, "active")
            self.assertEqual(result.granted_by, "local-user")
            self.assertFalse(result.already_granted)
            self.assertFalse(result.reactivated)

            grant_rows = permission_grant_rows(app_home)
            self.assertEqual(len(grant_rows), 1)
            self.assertEqual(grant_rows[0]["caller_plugin_id"], PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(grant_rows[0]["capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(grant_rows[0]["risk_class"], "high")
            self.assertEqual(grant_rows[0]["status"], "active")

            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            after_event_types = event_types(app_home)
            new_event_types = after_event_types[len(before_event_types) :]
            self.assertEqual(new_event_types, ("kernel.permission.granted",))
            assert_no_permission_prompt_events(self, after_event_types)

    def test_permission_gate_recovery_makes_promptability_not_promptable_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)

            recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )
            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "permission already admitted")
            self.assertEqual(result.effective_grant_state, "active")
            self.assertEqual(result.preflight_state, "ready")
            self.assertEqual(result.admission_state, "admitted")
            self.assertTrue(result.permission_allowed)

    def test_permission_gate_duplicate_recovery_after_absent_recovery_does_not_mutate(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)

            recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )
            first_recovery_event_types = event_types(app_home)
            first_recovery_grant_rows = permission_grant_rows(app_home)

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            self.assertEqual(result.recovery_state, "not_recovered")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "permission already admitted")
            self.assertEqual(result.effective_grant_state_before, "active")
            self.assertIsNone(result.grant_status)

            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, first_recovery_event_types)
            self.assertEqual(permission_grant_rows(app_home), first_recovery_grant_rows)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            assert_no_permission_prompt_events(self, after_event_types)

    def test_local_http_permission_gate_recovery_before_grant_creates_active_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            before_event_types = event_types(app_home)

            result = recover_system_permission_gate_prompt_from_local_http(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            self.assertEqual(result.recovery_state, "recovered")
            self.assertEqual(result.promptability, "promptable")
            self.assertEqual(result.effective_grant_state_before, "absent")
            self.assertEqual(result.caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(result.capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(result.selected_risk_class, "high")
            self.assertEqual(result.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
            self.assertEqual(result.grant_status, "active")
            self.assertIsNone(result.granted_by)
            self.assertIsNone(result.actor_id)
            self.assertFalse(result.already_granted)
            self.assertFalse(result.reactivated)

            grant_rows = permission_grant_rows(app_home)
            self.assertEqual(len(grant_rows), 1)
            self.assertEqual(grant_rows[0]["caller_plugin_id"], PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(grant_rows[0]["capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(grant_rows[0]["risk_class"], "high")
            self.assertEqual(grant_rows[0]["status"], "active")
            self.assertIsNone(grant_rows[0]["granted_by"])

            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            after_event_types = event_types(app_home)
            new_event_types = after_event_types[len(before_event_types) :]
            self.assertEqual(new_event_types, ("kernel.permission.granted",))
            assert_no_permission_prompt_events(self, after_event_types)

    def test_local_http_permission_gate_duplicate_recovery_after_absent_recovery_does_not_mutate(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)

            recover_system_permission_gate_prompt_from_local_http(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            first_recovery_event_types = event_types(app_home)
            first_recovery_grant_rows = permission_grant_rows(app_home)

            result = recover_system_permission_gate_prompt_from_local_http(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            self.assertEqual(result.recovery_state, "not_recovered")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "permission already admitted")
            self.assertEqual(result.effective_grant_state_before, "active")
            self.assertIsNone(result.grant_status)

            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, first_recovery_event_types)
            self.assertEqual(permission_grant_rows(app_home), first_recovery_grant_rows)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            assert_no_permission_prompt_events(self, after_event_types)

    def test_permission_gate_recovery_after_revoke_reactivates_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            grant_and_revoke_permission_gate(app_home)
            before_event_types = event_types(app_home)

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="recover-user",
            )

            self.assertEqual(result.recovery_state, "recovered")
            self.assertEqual(result.effective_grant_state_before, "revoked")
            self.assertEqual(result.grant_status, "active")
            self.assertEqual(result.granted_by, "recover-user")
            self.assertTrue(result.reactivated)
            self.assertFalse(result.already_granted)

            grant_rows = permission_grant_rows(app_home)
            self.assertEqual(len(grant_rows), 1)
            self.assertEqual(grant_rows[0]["status"], "active")
            self.assertIsNone(grant_rows[0]["revoked_by"])
            self.assertIsNone(grant_rows[0]["revoked_at"])
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            after_event_types = event_types(app_home)
            new_event_types = after_event_types[len(before_event_types) :]
            self.assertEqual(new_event_types, ("kernel.permission.granted",))
            assert_no_permission_prompt_events(self, after_event_types)

    def test_permission_gate_recovery_refuses_active_grant_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            grant_permission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            before_event_types = event_types(app_home)
            before_grant_rows = permission_grant_rows(app_home)

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            self.assertEqual(result.recovery_state, "not_recovered")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "permission already admitted")
            self.assertEqual(result.effective_grant_state_before, "active")
            self.assertIsNone(result.grant_status)
            self.assertFalse(result.already_granted)
            self.assertFalse(result.reactivated)

            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            assert_no_permission_prompt_events(self, after_event_types)

    def test_local_http_permission_gate_recovery_refuses_active_grant_without_mutation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            grant_permission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            before_event_types = event_types(app_home)
            before_grant_rows = permission_grant_rows(app_home)

            result = recover_system_permission_gate_prompt_from_local_http(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            self.assertEqual(result.recovery_state, "not_recovered")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "permission already admitted")
            self.assertEqual(result.effective_grant_state_before, "active")
            self.assertIsNone(result.grant_status)
            self.assertFalse(result.already_granted)
            self.assertFalse(result.reactivated)

            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            assert_no_permission_prompt_events(self, after_event_types)

    def test_local_http_permission_gate_recovery_after_revoke_reactivates_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            grant_and_revoke_permission_gate(app_home)
            before_event_types = event_types(app_home)

            result = recover_system_permission_gate_prompt_from_local_http(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            self.assertEqual(result.recovery_state, "recovered")
            self.assertEqual(result.promptability, "promptable")
            self.assertEqual(result.effective_grant_state_before, "revoked")
            self.assertEqual(result.grant_status, "active")
            self.assertIsNone(result.granted_by)
            self.assertIsNone(result.actor_id)
            self.assertTrue(result.reactivated)
            self.assertFalse(result.already_granted)

            grant_rows = permission_grant_rows(app_home)
            self.assertEqual(len(grant_rows), 1)
            self.assertEqual(grant_rows[0]["status"], "active")
            self.assertIsNone(grant_rows[0]["granted_by"])
            self.assertIsNone(grant_rows[0]["revoked_by"])
            self.assertIsNone(grant_rows[0]["revoked_at"])
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            after_event_types = event_types(app_home)
            new_event_types = after_event_types[len(before_event_types) :]
            self.assertEqual(new_event_types, ("kernel.permission.granted",))
            assert_no_permission_prompt_events(self, after_event_types)

    def test_permission_gate_recovery_rejects_non_cli_origin_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            before_event_types = event_types(app_home)
            before_grant_rows = permission_grant_rows(app_home)

            with self.assertRaisesRegex(PermissionRecoveryCommandError, "trusted CLI only"):
                recover_system_permission_gate_prompt(
                    home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                )

            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            assert_no_permission_prompt_events(self, after_event_types)

    def test_local_http_permission_gate_recovery_rejects_non_http_origin_without_mutation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            before_event_types = event_types(app_home)
            before_grant_rows = permission_grant_rows(app_home)

            with self.assertRaisesRegex(PermissionRecoveryCommandError, "local HTTP only"):
                recover_system_permission_gate_prompt_from_local_http(
                    home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            assert_no_permission_prompt_events(self, after_event_types)

    def test_not_promptable_source_only_state_does_not_mutate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            before_event_types = event_types(app_home)
            before_grant_rows = permission_grant_rows(app_home)

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            self.assertEqual(result.recovery_state, "not_recovered")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertIsNone(result.grant_status)
            self.assertEqual(result.effective_grant_state_before, "unknown")
            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            assert_no_permission_prompt_events(self, after_event_types)

    def test_missing_database_does_not_initialize_or_mutate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            self.assertEqual(result.recovery_state, "not_recovered")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.effective_grant_state_before, "unavailable")
            self.assertIsNone(result.grant_status)
            self.assertFalse(database_path(app_home).exists())

    def test_local_http_permission_gate_recovery_missing_database_does_not_initialize(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = recover_system_permission_gate_prompt_from_local_http(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            self.assertEqual(result.recovery_state, "not_recovered")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.effective_grant_state_before, "unavailable")
            self.assertIsNone(result.grant_status)
            self.assertFalse(database_path(app_home).exists())

    def test_grant_read_error_refuses_recovery_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute("DROP TABLE permission_grants")
                connection.commit()
            before_event_types = event_types(app_home)

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            self.assertEqual(result.recovery_state, "not_recovered")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "diagnostic unavailable")
            self.assertEqual(result.effective_grant_state_before, "unavailable")
            self.assertIsNone(result.grant_status)
            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            assert_no_permission_prompt_events(self, after_event_types)


if __name__ == "__main__":
    unittest.main()
