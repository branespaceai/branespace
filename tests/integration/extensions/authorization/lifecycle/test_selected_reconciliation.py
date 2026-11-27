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
from branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies import (
    AuthorizationCeremonyJournal,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    maintenance_scope,
    refresh_grant_key,
)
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
                    AuthorizationCeremonyJournal,
                    "publish_candidate",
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
            self.assertEqual(after.effects, interrupted.effects)
            self.assertEqual(after.validations, interrupted.validations)
            self.assertEqual(self.inspect(), after)
            self.assertEqual(len(self.sockets), 1)

    @contextmanager
    def interrupted_refresh(self, method, *, target=AuthorizationCeremonyJournal):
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
                self.assertEqual(self.recover(after, vault), after)
            self.assertEqual(after.pointer, before.pointer)
            self.assertEqual(after.lifecycle.state, "outcome_unknown")
            self.assertEqual(after.operations[-1].state.outcome, "outcome_unknown")
            self.assertTrue(after.lease.unresolved)
            self.assertEqual(after.custody[-1].state.status, "quarantined")
            self.assertEqual(self.inspect(), after)
            self.assertEqual(vault.values, saved)

    def test_published_refresh_settles_without_reloading_provider_or_credentials(self):
        with (
            self.interrupted_refresh("settle_published") as (_, interrupted, vault),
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
            self.assertEqual(self.recover(after, vault), after)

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
            self.assertEqual(after.effects, interrupted.effects)
            self.assertEqual(after.validations, interrupted.validations)
            self.assertIsNone(after.lease.operation_id)
            self.assertEqual(len(vault.values), 1)
            self.assertEqual(self.inspect(), after)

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
        with self.interrupted_refresh("publish_candidate") as (before, interrupted, vault):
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
        with self.interrupted_refresh("publish_candidate") as (_, interrupted, vault):
            original = getattr(AuthorizationCeremonyJournal, method)
            armed, provider = [False], self.reopen()

            def mark(store, **kwargs):
                result = original(store, **kwargs)
                armed[0] = True
                return result

            class FaultedProvider:
                @contextmanager
                def session(inner, **kwargs):
                    with provider.session(**kwargs) as session:
                        transaction = session.transaction

                        @contextmanager
                        def faulted():
                            with transaction() as scope:
                                yield scope
                            if armed[0]:
                                armed[0] = False
                                raise TransactionCommitOutcomeUnknownError(
                                    "synthetic_recovery_ack_lost"
                                )

                        session.transaction = faulted
                        yield session

            with (
                patch.object(AuthorizationCeremonyJournal, method, mark),
                patch(
                    "socket.getaddrinfo",
                    side_effect=AssertionError("unknown commit retried exchange"),
                ),
            ):
                with self.assertRaises(reconciliation.OAuthReconciliationOutcomeUnknown) as error:
                    self.recover(interrupted, vault, provider=FaultedProvider())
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
            "publish_candidate" if validated else "read_candidate",
            target=AuthorizationCeremonyJournal if validated else OAuthCredentialVault,
        ) as (_, before, vault):
            provider, commits = self.reopen(), []

            class FaultedProvider:
                @contextmanager
                def session(inner, **kwargs):
                    with provider.session(**kwargs) as session:
                        if not kwargs.get("readonly", False):
                            original = session.transaction

                            @contextmanager
                            def transaction():
                                with original() as scope:
                                    yield scope
                                commits.append(True)
                                if len(commits) == 1:
                                    raise TransactionCommitOutcomeUnknownError(
                                        "synthetic_vault_guard_ack_lost"
                                    )

                            session.transaction = transaction
                        yield session

            saved = dict(vault.values)
            with patch.object(
                vault, "read_secret", side_effect=AssertionError("unconfirmed vault read")
            ) as read:
                with self.assertRaises(reconciliation.OAuthReconciliationOutcomeUnknown):
                    self.recover(before, vault, provider=FaultedProvider())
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
