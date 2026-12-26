from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.permissions import (
    inspect_system_permission_gate_promptability,
)
from branespace.app.services.governance.permissions.commands import (
    PermissionGrantCommandOutcomeUnknown,
)
from branespace.app.services.governance.permissions.recovery_commands import (
    PermissionRecoveryCommandError,
    PermissionRecoveryCommandOutcomeUnknown,
    recover_system_permission_gate_prompt,
    recover_system_permission_gate_prompt_from_local_http,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from tests.support.capabilities.admission import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    grant_permission_gate,
    initialized_permission_gate_home,
    permission_grant_rows,
    remove_canonical_grant_projection,
)
from tests.support.capabilities.local_http import (
    assert_no_permission_prompt_events,
    capability_invocation_trace_events,
    command_idempotency_rows,
    event_types,
)
from tests.support.substrate.home import initialized_home


def recover_cli(home: Path, **options):
    return recover_system_permission_gate_prompt(
        home=home,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        **options,
    )


def recover_http(home: Path):
    return recover_system_permission_gate_prompt_from_local_http(
        home=home,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
    )


class PermissionRecoveryCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = self.enterContext(tempfile.TemporaryDirectory())

    def _assert_effects(self, home, expected_events):
        self.assertEqual(command_idempotency_rows(home), ())
        self.assertEqual(capability_invocation_trace_events(home), ())
        events = event_types(home)
        self.assertEqual(events, expected_events)
        assert_no_permission_prompt_events(self, events)

    @contextmanager
    def _unchanged(self, home):
        events = event_types(home)
        grants = permission_grant_rows(home)
        yield
        self.assertEqual(permission_grant_rows(home), grants)
        self._assert_effects(home, events)

    def _assert_recovered(self, home, before, result, *, previous, actor):
        self.assertEqual(result.recovery_state, "recovered")
        self.assertEqual(result.promptability, "promptable")
        self.assertEqual(result.effective_grant_state_before, previous)
        self.assertEqual(result.caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(result.capability_name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(result.selected_risk_class, "high")
        self.assertEqual(result.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(result.grant_status, "active")
        self.assertFalse(result.already_granted)
        self.assertIs(result.reactivated, previous == "revoked")

        rows = permission_grant_rows(home)
        self.assertEqual(len(rows), 1)
        grant = rows[0]
        self.assertEqual(grant["caller_plugin_id"], PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(grant["capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(grant["risk_class"], "high")
        self.assertEqual(grant["status"], "active")
        self.assertIsNone(grant["revoked_by"])
        self.assertIsNone(grant["revoked_at"])
        if actor is None:
            self.assertIsNone(result.actor_id)
            self.assertIsNone(result.granted_by)
            self.assertIsNone(grant["granted_by"])
        else:
            self.assertEqual(result.actor_id, actor)
            self.assertEqual(result.granted_by, actor)
            self.assertEqual(grant["granted_by"], actor)
        self._assert_effects(home, before + ("kernel.permission.granted",))

    def _assert_refused(self, result, previous, *, reason=None):
        self.assertEqual(result.recovery_state, "not_recovered")
        self.assertEqual(result.promptability, "not_promptable")
        self.assertEqual(result.effective_grant_state_before, previous)
        if reason is not None:
            self.assertEqual(result.promptability_reason, reason)
        self.assertIsNone(result.grant_status)
        self.assertFalse(result.already_granted)
        self.assertFalse(result.reactivated)

    def test_selected_recovery_retains_explicit_provider_for_diagnostics_and_write(self):
        home = initialized_permission_gate_home(self.tmpdir)
        with (
            closing(select_core_storage(home)) as selected,
            patch(
                "branespace.app.runtime.storage.selection.select_core_storage",
                side_effect=AssertionError("unexpected default reselection"),
            ),
        ):
            result = recover_cli(home, storage_provider=selected.conversation_storage())
        self.assertEqual(result.recovery_state, "recovered")
        self.assertEqual(len(permission_grant_rows(home)), 1)

    def test_recovery_preserves_unknown_grant_outcome_without_retry(self):
        home = initialized_permission_gate_home(self.tmpdir)
        with (
            patch(
                "branespace.app.services.governance.permissions.recovery_commands."
                "_grant_permission_through_lifecycle",
                side_effect=PermissionGrantCommandOutcomeUnknown("unconfirmed"),
            ) as grant,
            self.assertRaises(PermissionRecoveryCommandOutcomeUnknown),
        ):
            recover_cli(home)
        self.assertEqual(grant.call_count, 1)
        self.assertEqual(permission_grant_rows(home), ())

    def test_permission_gate_recovery_before_grant_creates_active_grant(self) -> None:
        home = initialized_permission_gate_home(self.tmpdir)
        before = event_types(home)
        result = recover_cli(home, actor_id="local-user")
        self._assert_recovered(home, before, result, previous="absent", actor="local-user")

    def test_local_http_permission_gate_recovery_before_grant_creates_active_grant(
        self,
    ) -> None:
        home = initialized_permission_gate_home(self.tmpdir)
        before = event_types(home)
        result = recover_http(home)
        self._assert_recovered(home, before, result, previous="absent", actor=None)

    def test_permission_gate_recovery_makes_promptability_not_promptable_active(self) -> None:
        home = initialized_permission_gate_home(self.tmpdir)
        recover_cli(home, actor_id="local-user")
        result = inspect_system_permission_gate_promptability(
            home=home, plugin_source_roots=(PLUGIN_SOURCE_ROOT,)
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
        home = initialized_permission_gate_home(self.tmpdir)
        recover_cli(home, actor_id="local-user")
        with self._unchanged(home):
            result = recover_cli(home, actor_id="local-user")
            self._assert_refused(result, "active", reason="permission already admitted")

    def test_local_http_permission_gate_duplicate_recovery_after_absent_recovery_does_not_mutate(
        self,
    ) -> None:
        home = initialized_permission_gate_home(self.tmpdir)
        recover_http(home)
        with self._unchanged(home):
            result = recover_http(home)
            self._assert_refused(result, "active", reason="permission already admitted")

    def test_permission_gate_recovery_after_revoke_reactivates_grant(self) -> None:
        home = initialized_permission_gate_home(self.tmpdir)
        grant_and_revoke_permission_gate(home)
        before = event_types(home)
        result = recover_cli(home, actor_id="recover-user")
        self._assert_recovered(home, before, result, previous="revoked", actor="recover-user")

    def test_local_http_permission_gate_recovery_after_revoke_reactivates_grant(
        self,
    ) -> None:
        home = initialized_permission_gate_home(self.tmpdir)
        grant_and_revoke_permission_gate(home)
        before = event_types(home)
        result = recover_http(home)
        self._assert_recovered(home, before, result, previous="revoked", actor=None)

    def test_permission_gate_recovery_refuses_active_grant_without_mutation(self) -> None:
        home = initialized_permission_gate_home(self.tmpdir)
        grant_permission_gate(home)
        with self._unchanged(home):
            result = recover_cli(home)
            self._assert_refused(result, "active", reason="permission already admitted")

    def test_local_http_permission_gate_recovery_refuses_active_grant_without_mutation(
        self,
    ) -> None:
        home = initialized_permission_gate_home(self.tmpdir)
        grant_permission_gate(home)
        with self._unchanged(home):
            result = recover_http(home)
            self._assert_refused(result, "active", reason="permission already admitted")

    def test_permission_gate_recovery_rejects_non_cli_origin_without_mutation(self) -> None:
        home = initialized_permission_gate_home(self.tmpdir)
        with (
            self._unchanged(home),
            self.assertRaisesRegex(PermissionRecoveryCommandError, "trusted CLI only"),
        ):
            recover_system_permission_gate_prompt(
                home=home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

    def test_local_http_permission_gate_recovery_rejects_non_http_origin_without_mutation(
        self,
    ) -> None:
        home = initialized_permission_gate_home(self.tmpdir)
        with (
            self._unchanged(home),
            self.assertRaisesRegex(PermissionRecoveryCommandError, "local HTTP only"),
        ):
            recover_system_permission_gate_prompt_from_local_http(
                home=home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

    def test_not_promptable_source_only_state_does_not_mutate(self) -> None:
        home = initialized_home(Path(self.tmpdir))
        with self._unchanged(home):
            result = recover_cli(home, actor_id="local-user")
            self._assert_refused(result, "unknown")

    def test_missing_database_does_not_initialize_or_mutate(self) -> None:
        home = ensure_home(Path(self.tmpdir) / ".branespace")
        result = recover_cli(home, actor_id="local-user")
        self._assert_refused(result, "unavailable")
        self.assertFalse(database_path(home).exists())

    def test_local_http_permission_gate_recovery_missing_database_does_not_initialize(
        self,
    ) -> None:
        home = ensure_home(Path(self.tmpdir) / ".branespace")
        result = recover_http(home)
        self._assert_refused(result, "unavailable")
        self.assertFalse(database_path(home).exists())

    def test_grant_read_error_refuses_recovery_without_mutation(self) -> None:
        home = initialized_permission_gate_home(self.tmpdir)
        remove_canonical_grant_projection(home)
        with self._unchanged(home):
            result = recover_cli(home, actor_id="local-user")
            self._assert_refused(result, "unavailable", reason="diagnostic unavailable")


if __name__ == "__main__":
    unittest.main()
