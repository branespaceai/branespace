"""Selected local recovery preserves token-exchange uncertainty across reopened sessions."""

import os
import time
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.server.features.governance.connections.oauth import AppOAuthCallbackEndpoint
from branespace.app.services.governance.authorizations.ceremony import exchange
from branespace.app.services.governance.authorizations.ceremony.discovery import (
    OAuthDiscoveryUnavailable,
)
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.lifecycle import reconciliation, refresh
from branespace.data_layer.common.authorization_journal.ceremony.commands import completion_write
from branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies import (
    AuthorizationCeremonyJournal,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.connections.oauth._authorization.refresh import (
    maintenance_scope,
    refresh_grant_key,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.extensions.authorization.lifecycle import ceremony_fixture
from tests.integration.extensions.authorization.lifecycle.test_http_callback import callback_client
from tests.integration.extensions.authorization.lifecycle.test_selected_refresh import (
    SelectedRefreshContract,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.support.http.fakes import FakeAuthorityVerifier


class SimulatedProcessExit(BaseException):
    pass


class _RecoveryCommitFault:
    """Observe the selected recovery writer after its real transaction commits."""

    def __init__(self, provider, after_commit):
        self.provider = provider
        self.after_commit = after_commit

    def preparation_reader(self):
        return self.provider.preparation_reader()

    @contextmanager
    def _fault(self, manager):
        transaction = manager.transaction

        @contextmanager
        def faulted(**options):
            with transaction(**options) as scope:
                yield scope
            self.after_commit()

        with patch.object(manager, "transaction", faulted):
            yield

    @contextmanager
    def phase_session(self, **kwargs):
        with (
            self.provider.phase_session(**kwargs) as owner,
            self._fault(owner._session.transactions),
        ):
            yield owner

    @contextmanager
    def session(self, **kwargs):
        with self.provider.session(**kwargs) as session:
            if kwargs.get("readonly", False):
                yield session
            else:
                with self._fault(session):
                    yield session


class SelectedReconciliationContract(CallbackRecoveryFixture):
    initial = SelectedRefreshContract.initial
    refresh = SelectedRefreshContract.refresh

    def recover(self, snapshot, vault, *, provider=None):
        with patch.object(
            reconciliation, "OAuthCredentialVault", side_effect=lambda: OAuthCredentialVault(vault)
        ):
            return reconciliation.reconcile_oauth_operation(
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                core_port=8765,
                operation_id=snapshot.operations[-1].record.payload["operation_id"],
                storage_provider=self.reopen() if provider is None else provider,
            )

    def test_validated_refresh_recovers_without_repeating_exchange(self):
        with (
            self.initial() as (before, vault),
            self.network(
                (
                    dict(
                        access_token="synthetic-recovered-access",
                        refresh_token="synthetic-recovered-refresh",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ),
        ):
            with (
                patch.object(
                    completion_write,
                    "publish_refresh_candidate",
                    side_effect=SimulatedProcessExit,
                ),
                self.assertRaises(SimulatedProcessExit),
            ):
                self.refresh(before, vault)
            interrupted = self.inspect()
            self.assertEqual(interrupted.lifecycle.state, "refreshing")
            self.assertEqual(interrupted.pointer, before.pointer)
            self.assertEqual(interrupted.custody[-1].state.status, "written")
            with patch(
                "socket.getaddrinfo", side_effect=AssertionError("recovery performed DNS")
            ) as dns:
                after = self.recover(interrupted, vault)
                dns.assert_not_called()
            self.assertEqual(after.lifecycle.state, "ready")
            self.assertEqual(after.binding, before.binding)
            self.assertEqual(after.pointer_revision, before.pointer_revision + 1)
            history = self.inspect()
            ceremony_fixture.assert_current_matches_history(self, history, after)
            self.assertEqual(after.effects, interrupted.effects)
            self.assertCountEqual(after.validations, interrupted.validations)
            self.assertEqual(history.effects, interrupted.effects)
            self.assertEqual(history.validations, interrupted.validations)
            self.assertEqual(len(self.sockets), 1)

    @contextmanager
    def interrupted_refresh(self, method, *, target=completion_write):
        with (
            self.initial() as (before, vault),
            self.network(
                (
                    dict(
                        access_token="synthetic-interrupted-access",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ),
        ):
            with (
                patch.object(target, method, side_effect=SimulatedProcessExit),
                self.assertRaises(SimulatedProcessExit),
            ):
                self.refresh(before, vault)
            yield before, self.inspect(), vault

    def test_interrupted_before_dispatch_proves_absence_and_preserves_old_pointer(self):
        with self.interrupted_refresh("read_candidate", target=OAuthCredentialVault) as (
            before,
            interrupted,
            vault,
        ):
            self.assertFalse(interrupted.effects[-1].state.dispatched)
            with patch(
                "socket.getaddrinfo", side_effect=AssertionError("local recovery performed DNS")
            ):
                after = self.recover(interrupted, vault)
            self.assertEqual(after.pointer, before.pointer)
            self.assertEqual(after.lifecycle.state, "ready")
            self.assertEqual(after.operations[-1].state.outcome, "no_effect")
            self.assertEqual(after.custody[-1].state.status, "proven_deleted")
            self.assertEqual(len(vault.values), 1)

    def test_interrupted_dispatch_retains_unknown_outcome_and_private_custody(self):
        with self.interrupted_refresh("post_once", target=refresh.OAuthTokenHttpTransport) as (
            before,
            interrupted,
            vault,
        ):
            saved = dict(vault.values)
            self.assertTrue(interrupted.effects[-1].state.dispatched)
            with patch(
                "socket.getaddrinfo",
                side_effect=AssertionError("unknown recovery retried exchange"),
            ):
                after = self.recover(interrupted, vault)
                history = self.inspect()
                ceremony_fixture.assert_current_matches_history(self, history, after)
                self.assertEqual(self.recover(history, vault), history)
            self.assertEqual(after.pointer, before.pointer)
            self.assertEqual(after.lifecycle.state, "outcome_unknown")
            self.assertEqual(
                SelectedRefreshContract.latest_operation(self, after), history.operations[-1]
            )
            self.assertEqual(history.operations[-1].state.outcome, "outcome_unknown")
            self.assertTrue(after.lease.unresolved)
            self.assertEqual(
                SelectedRefreshContract.latest_credential(self, after), history.custody[-1]
            )
            self.assertEqual(history.custody[-1].state.status, "quarantined")
            self.assertEqual(vault.values, saved)

    @contextmanager
    def interrupted_publication(self):
        # Live refresh commits publication and settlement together. Only recovery
        # can durably publish a validated candidate before settling it.
        with self.interrupted_refresh("publish_refresh_candidate") as (_, validated, vault):
            with (
                patch.object(
                    AuthorizationCeremonyJournal,
                    "settle_published",
                    side_effect=SimulatedProcessExit,
                ),
                self.assertRaises(SimulatedProcessExit),
            ):
                self.recover(validated, vault)
            published = self.inspect()
            self.assertNotEqual(published.pointer, validated.pointer)
            self.assertEqual(published.lifecycle.state, "refreshing")
            self.assertEqual(published.effects, validated.effects)
            self.assertEqual(published.validations, validated.validations)
            yield published, vault

    def test_published_refresh_settles_without_reloading_provider_or_credentials(self):
        with (
            self.interrupted_publication() as (interrupted, vault),
            patch.object(
                reconciliation,
                "resume_refresh_attempt",
                side_effect=AssertionError("published recovery loaded provider"),
            ),
            patch.object(
                OAuthCredentialVault,
                "read_candidate",
                side_effect=AssertionError("published recovery read credential"),
            ),
        ):
            after = self.recover(interrupted, vault)
            self.assertEqual(after.lifecycle.state, "ready")
            self.assertEqual(after.pointer, interrupted.pointer)
            self.assertEqual(after.pointer_revision, interrupted.pointer_revision)
            history = self.inspect()
            ceremony_fixture.assert_current_matches_history(self, history, after)
            self.assertEqual(self.recover(history, vault), history)
            self.assertEqual(len(self.sockets), 1)

    def test_validated_code_exchange_recovers_after_remount_and_expired_dispatch_budget(self):
        with self.pending_callback() as (query, uri, vault):
            with (
                self.callback_context(query, uri) as (attempt, validated),
                patch.object(
                    AuthorizationCeremonyJournal,
                    "publish_candidate",
                    side_effect=SimulatedProcessExit,
                ),
                self.assertRaises(SimulatedProcessExit),
            ):
                exchange.exchange_authorization_code(attempt, validated)
            interrupted = self.inspect()
            self.remount()
            deadline = interrupted.operations[-1].record.payload["deadline_epoch_ms"]
            with (
                patch.object(time, "time_ns", return_value=(deadline + 1) * 1_000_000),
                patch(
                    "socket.getaddrinfo", side_effect=AssertionError("code recovery performed DNS")
                ),
            ):
                after = self.recover(interrupted, vault)
            self.assertEqual(after.lifecycle.state, "ready")
            history = self.inspect()
            ceremony_fixture.assert_current_matches_history(self, history, after)
            self.assertEqual(after.effects, interrupted.effects)
            self.assertEqual(after.validations, interrupted.validations)
            self.assertEqual(history.effects, interrupted.effects)
            self.assertEqual(history.validations, interrupted.validations)
            self.assertIsNone(after.lease.operation_id)
            self.assertEqual(len(vault.values), 1)

    def test_http_cancellation_captures_one_provider_and_proves_pending_deletion(self):
        with self.pending_callback() as (_, _, vault):
            interrupted = self.inspect()
            endpoint = AppOAuthCallbackEndpoint(
                storage_provider=self.reopen(),
                app_home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                core_port=8765,
            )
            with (
                patch.object(
                    reconciliation,
                    "OAuthCredentialVault",
                    side_effect=lambda: OAuthCredentialVault(vault),
                ),
                patch("socket.getaddrinfo", side_effect=AssertionError("cancel performed DNS")),
                callback_client(
                    endpoint,
                    FakeAuthorityVerifier(),
                ) as client,
            ):
                response = client.post(
                    f"/api/v1/connections/{self.connection.connection_id}/oauth/actions/cancel",
                    json={
                        "operation_id": interrupted.operations[-1].record.payload["operation_id"]
                    },
                    headers={"Authorization": "Bearer fixture"},
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
            after = self.inspect()
            self.assertEqual(after.lifecycle.state, "absent")
            self.assertEqual(after.operations[-1].state.outcome, "no_effect")
            self.assertEqual(vault.values, {})

    def test_revoked_refresh_grant_prevents_candidate_read_and_publication(self):
        with self.interrupted_refresh("publish_refresh_candidate") as (before, interrupted, vault):
            saved = dict(vault.values)
            key = refresh_grant_key(
                maintenance_scope(binding=before.binding, approval=before.approvals[-1])
            )
            with self.reopen().session() as session:
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session,
                ).revoke(**key, actor_id="local.node.operator")
            with patch.object(
                vault, "read_secret", side_effect=AssertionError("revoked read")
            ) as read:
                with self.assertRaises(OAuthDiscoveryUnavailable):
                    self.recover(interrupted, vault)
                read.assert_not_called()
            self.assertEqual(self.inspect(), interrupted)
            self.assertEqual(vault.values, saved)

    def lose_acknowledgement(self, method):
        with self.interrupted_refresh("publish_refresh_candidate") as (_, interrupted, vault):
            original = getattr(AuthorizationCeremonyJournal, method)
            armed, lost, provider = [False], [], self.reopen()

            def mark(store, **kwargs):
                result = original(store, **kwargs)
                armed[0] = True
                return result

            def lose_commit():
                if armed[0]:
                    armed[0] = False
                    lost.append(method)
                    raise TransactionCommitOutcomeUnknownError("synthetic_recovery_ack_lost")

            faulted = _RecoveryCommitFault(provider, lose_commit)
            with (
                patch.object(AuthorizationCeremonyJournal, method, mark),
                patch(
                    "socket.getaddrinfo",
                    side_effect=AssertionError("unknown commit retried exchange"),
                ),
            ):
                with self.assertRaises(reconciliation.OAuthReconciliationOutcomeUnknown) as error:
                    self.recover(interrupted, vault, provider=faulted)
                self.assertEqual(lost, [method])
                self.assertEqual(
                    error.exception.operation_id,
                    interrupted.operations[-1].record.payload["operation_id"],
                )
            published = self.inspect()
            self.assertNotEqual(published.pointer, interrupted.pointer)
            self.assertEqual(published.effects, interrupted.effects)
            self.assertEqual(
                published.lifecycle.state,
                "refreshing" if method == "recover_candidate" else "ready",
            )
            with patch.object(
                OAuthCredentialVault, "read_candidate", side_effect=AssertionError("published read")
            ):
                after = self.recover(published, vault)
            self.assertEqual(after.lifecycle.state, "ready")
            self.assertEqual(after.pointer, published.pointer)

    def test_lost_recovery_publication_acknowledgement_stops_before_settlement(self):
        self.lose_acknowledgement("recover_candidate")

    def test_lost_recovery_settlement_acknowledgement_keeps_read_only_reinspection(self):
        self.lose_acknowledgement("settle_published")

    def vault_guard_unknown(self, *, validated):
        with self.interrupted_refresh(
            "publish_refresh_candidate" if validated else "read_candidate",
            target=completion_write if validated else OAuthCredentialVault,
        ) as (_, before, vault):
            provider, commits = self.reopen(), []

            def lose_first_commit():
                commits.append(True)
                if len(commits) == 1:
                    raise TransactionCommitOutcomeUnknownError("synthetic_vault_guard_ack_lost")

            faulted = _RecoveryCommitFault(provider, lose_first_commit)
            saved = dict(vault.values)
            with patch.object(
                vault, "read_secret", side_effect=AssertionError("unconfirmed vault read")
            ) as read:
                with self.assertRaises(reconciliation.OAuthReconciliationOutcomeUnknown):
                    self.recover(before, vault, provider=faulted)
                read.assert_not_called()
            self.assertEqual(commits, [True])
            self.assertEqual(self.inspect(), before)
            self.assertEqual(vault.values, saved)

    def test_lost_candidate_read_guard_acknowledgement_stays_unknown(self):
        self.vault_guard_unknown(validated=True)

    def test_lost_absence_guard_acknowledgement_stops_before_another_writer(self):
        self.vault_guard_unknown(validated=False)


class SQLiteSelectedReconciliationTests(SelectedReconciliationContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedReconciliationTests(SelectedReconciliationContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
