"""Browser authority and statistics through native storage ports."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

from branespace.kernel.domain.governance.http_command_authority import (
    LocalShellBrowserBindingRevocation,
)
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    OUTPUT_TOKENS,
    NativeStatsObservation,
)
from branespace.kernel.ports.governance.browser_bindings import (
    BindingConflictError,
    BindingQuotaExceededError,
)
from branespace.kernel.services.substrate.events.token_usage import token_usage_summary
from tests.integration.governance.authority.test_local_shell_browser_binding_store import (
    _registration,
)


class LocalAuthorityContract:
    def test_shared_permission_and_embedding_reads_withhold_false_cleanup(self):
        from tests.integration.models.provider_options.test_selected_storage import (
            assert_shared_authority_read_cleanup,
        )

        assert_shared_authority_read_cleanup(self, self.provider())

    def test_preparation_cursor_row_reuses_only_current_read_phase(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            assert_preparation_cursor_row_owned_reuse,
        )

        assert_preparation_cursor_row_owned_reuse(self, self.provider())

    def test_unconfirmed_read_cleanup_withholds_browser_binding(self):
        from tests.integration.governance.authority.test_local_shell_browser_binding_store import (
            assert_unconfirmed_binding_read_withheld,
        )

        assert_unconfirmed_binding_read_withheld(self, self.store())

    def test_browser_registration_reopen_observation_revocation_and_rebuild(self):
        registration = _registration()
        first = self.store().register(registration, active_binding_limit=16)
        self.assertTrue(first.created)
        self.assertEqual(
            self.store().get_by_registration_request(registration.registration_request_id),
            first.binding,
        )
        self.assertFalse(self.store().register(registration, active_binding_limit=16).created)
        self.assertTrue(
            self.store().is_active(
                registration.binding_id,
                installation_id=registration.installation_id,
                shell_origin=registration.shell_origin,
            )
        )
        self.assertEqual(
            self.store().list_for_installation(registration.installation_id), (first.binding,)
        )
        self.store().record_last_used(binding_id=registration.binding_id)
        observed = self.store().get(registration.binding_id)
        self.assertIsNotNone(observed.last_used_at)
        request = LocalShellBrowserBindingRevocation(
            registration.binding_id, str(uuid4()), "user_requested"
        )
        revoked = self.store().revoke(request)
        self.assertFalse(revoked.binding.active)
        self.assertFalse(self.store().revoke(request).created)
        self.assertEqual(self.store().get(registration.binding_id), revoked.binding)
        self.assertEqual(self.store().rebuild_projection(), 1)
        self.assertFalse(self.store().get(registration.binding_id).active)

    def test_statistics_record_idempotence_read_and_rebuild(self):
        observation = NativeStatsObservation(
            str(uuid4()),
            "plugin.agent",
            "model.infer",
            "provider.model",
            "plugin.model",
            {INPUT_TOKENS: 100, OUTPUT_TOKENS: 25},
        )
        self.statistics_repository().record(observation)
        self.statistics_repository().record(observation)
        today = datetime.now(UTC).date()
        summary = token_usage_summary(self.statistics_repository(), days=7, today=today)
        self.assertEqual((summary.total_tokens, summary.reported_calls), (125, 1))
        self.statistics_repository().rebuild()
        self.assertEqual(
            token_usage_summary(self.statistics_repository(), days=7, today=today), summary
        )

    def _register_at_quota(self):
        registration = _registration()
        self.store().register(registration, active_binding_limit=1)
        with self.assertRaises(BindingConflictError):
            self.store().register(
                replace(registration, shell_origin="http://127.0.0.1:65534"), active_binding_limit=1
            )
        other = replace(
            registration,
            binding_id=str(uuid4()),
            binding_brane_id=str(uuid4()),
            registration_request_id=str(uuid4()),
            registration_grant_id=str(uuid4()),
        )
        with self.assertRaises(BindingQuotaExceededError):
            self.store().register(other, active_binding_limit=1)
        return registration
