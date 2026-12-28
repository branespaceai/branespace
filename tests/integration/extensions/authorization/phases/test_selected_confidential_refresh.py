"""One confidential-client refresh contract on each selected storage adapter."""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from branespace.app.services.governance.authorizations.ceremony import exchange
from branespace.app.services.governance.authorizations.lifecycle import refresh_credentials
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.services.connections.oauth._authorization.refresh import (
    maintenance_scope,
)
from tests.integration.extensions.authorization.lifecycle import test_selected_refresh as selected
from tests.integration.extensions.authorization.registration_storage import selection_fixture
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.integration.substrate.restore.mysql import test_authorization_contracts as mysql
from tests.integration.substrate.restore.oracle import test_authorization_contracts as oracle
from tests.integration.substrate.restore.sqlserver import test_authorization_contracts as sqlserver


class ConfidentialRefreshContract(CallbackRecoveryFixture):
    client_auth_method = "client_secret_basic"
    initial = selected.SelectedRefreshContract.initial
    refresh = selected.SelectedRefreshContract.refresh
    _revoke_refresh_grant = selected.SelectedRefreshContract._revoke_refresh_grant
    latest_operation = selected.SelectedRefreshContract.latest_operation
    latest_effect = selected.SelectedRefreshContract.latest_effect
    binding_approval = selected.SelectedRefreshContract.binding_approval
    assert_durable_current = selected.SelectedRefreshContract.assert_durable_current

    def documents(self):
        resource, issuer = super().documents()
        issuer["token_endpoint_auth_methods_supported"] = [self.client_auth_method]
        return resource, issuer

    @contextmanager
    def client_vault(self):
        vault = Mock()
        vault.read_secret.return_value = SecretValue("disposable-selected-client-secret")
        with (
            patch.object(exchange, "default_secret_vault_registry", return_value=vault),
            patch.object(refresh_credentials, "default_secret_vault_registry", return_value=vault),
        ):
            yield vault

    def _disconnect_rotation_inventory(self, *, complete_inventory):
        from branespace.app.services.governance.authorizations.custody import credentials
        from branespace.app.services.governance.authorizations.lifecycle import disconnect
        from branespace.data_layer.common.authorization_journal.ceremony.history import dependencies
        from tests.integration.extensions.authorization.registration_storage.test_disconnect import (
            DisconnectContract,
        )

        with self.client_vault(), self.initial() as (previous, vault):
            for _ in range(4):
                with self.network(
                    (
                        dict(
                            access_token="disposable-old-custody",
                            token_type="Bearer",
                            expires_in=110,
                        ),
                    )
                ):
                    previous = self.refresh(previous, vault)
            complete = self.inspect()
            inventory = {item.record["subject_id"] for item in complete.custody}
            self.assertGreaterEqual(len(inventory), 6)
            self.assertTrue(any(item.state.status == "proven_deleted" for item in complete.custody))
            with (
                DisconnectContract.complete_disconnect_commands(self, enabled=complete_inventory),
                patch.object(dependencies, "_KEYS", 2),
                patch.object(dependencies, "_ROWS", 2),
                patch.object(credentials, "default_secret_vault_registry", return_value=vault),
            ):
                current = disconnect.disconnect_oauth_authorization(
                    home=self.home,
                    connection_id=self.connection.connection_id,
                    storage_provider=self.reopen(),
                )
            self.assertEqual(current.lifecycle.state, "disconnected")
            self.assertEqual({item.record["subject_id"] for item in current.custody}, inventory)
            self.assertTrue(all(item.state.status == "proven_deleted" for item in current.custody))
            self.assertEqual(vault.values, {})
            self.assertEqual(self.inspect(), current)

    def test_revoked_maintenance_grant_during_client_read_prevents_dispatch(self):
        with self.client_vault() as client, self.initial() as (previous, vault):
            authority = maintenance_scope(
                binding=previous.binding, approval=self.binding_approval(previous)
            )
            client.read_secret.reset_mock()

            def revoke(ref):
                self.assertEqual(ref, SecretRef.parse(self.client_secret_ref))
                self._revoke_refresh_grant(authority)
                return SecretValue("disposable-selected-client-secret")

            client.read_secret.side_effect = revoke
            with self.network(()):
                current = self.refresh(previous, vault)
            self.assertEqual(self.sockets, [])
            self.assertFalse(self.latest_effect(current).state.dispatched)
            self.assertEqual(self.latest_operation(current).state.outcome, "no_effect")
            self.assertEqual(current.pointer, previous.pointer)
            self.assertIsNone(current.lease.operation_id)
            client.read_secret.assert_called_once_with(SecretRef.parse(self.client_secret_ref))
            self.assert_durable_current(current)

    def test_fixed_receipt_commit_then_revocation_preserves_reservation_before_cancellation(self):
        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh,
            refresh_receipts,
        )
        from branespace.kernel.services.connections.oauth._authorization.refresh_commands import (
            ReserveRefresh,
        )

        with self.client_vault(), self.initial() as (previous, vault):
            authority = maintenance_scope(
                binding=previous.binding, approval=self.binding_approval(previous)
            )
            adopted, original = [], refresh_receipts._adopt

            def revoke_after_adoption(attempt, command, result):
                original(attempt, command, result)
                if type(command) is ReserveRefresh and result.reservation is not None:
                    adopted.append(attempt._effect)
                    self._revoke_refresh_grant(authority)

            with (
                patch.object(
                    refresh._RefreshAttempt, "_transition", refresh_receipts.execute_transition
                ),
                patch.object(refresh_receipts, "_adopt", revoke_after_adoption),
                self.network(()),
            ):
                current = self.refresh(previous, vault)
            self.assertEqual(len(adopted), 1)
            self.assertEqual(adopted[0].state.stage, "reserved")
            self.assertEqual(self.sockets, [])
            self.assertEqual(self.latest_operation(current).state.outcome, "no_effect")
            self.assertEqual(current.pointer, previous.pointer)
            self.assert_durable_current(current)

    def test_fixed_receipt_publication_then_denial_does_not_resettle_committed_state(self):
        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh,
            refresh_receipts,
        )
        from branespace.kernel.services.connections.oauth._authorization.refresh_commands import (
            PublishRefreshCandidate,
        )

        with self.client_vault(), self.initial() as (previous, vault):
            authority = maintenance_scope(
                binding=previous.binding, approval=self.binding_approval(previous)
            )
            published, original = [], refresh_receipts._adopt

            def deny_after_publication(attempt, command, result):
                original(attempt, command, result)
                if type(command) is PublishRefreshCandidate:
                    published.append(result.value)
                    self._revoke_refresh_grant(authority)
                    raise refresh.OAuthRefreshUnavailable

            with (
                patch.object(
                    refresh._RefreshAttempt, "_transition", refresh_receipts.execute_transition
                ),
                patch.object(refresh_receipts, "_adopt", deny_after_publication),
                self.network(
                    (
                        dict(
                            access_token="disposable-receipt-publication",
                            token_type="Bearer",
                            expires_in=110,
                        ),
                    )
                ),
                self.assertRaises(refresh.OAuthRefreshUnavailable),
            ):
                self.refresh(previous, vault)
            self.assertEqual(len(published), 1)
            self.assertEqual(published[0].lifecycle.state, "ready")
            self.assertEqual(self.latest_operation(published[0]).state.outcome, "succeeded")
            self.assertEqual(published[0].pointer_revision, previous.pointer_revision + 1)
            self.assert_durable_current(published[0])

    def test_fixed_receipt_missing_acknowledgement_never_retries_committed_reservation(self):
        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh,
            refresh_receipts,
        )
        from branespace.data_layer.common.authorization_journal.phase.ownership import (
            LogicalRefreshSession,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )
        from branespace.kernel.services.connections.oauth._authorization.refresh_commands import (
            ReadRefreshReceipt,
        )

        with self.client_vault(), self.initial() as (previous, vault):
            original, attempts = LogicalRefreshSession.read_oauth_refresh_current, []

            def lose_receipt(owner, request):
                if type(request) is ReadRefreshReceipt:
                    attempts.append(request.expected_event)
                    raise AuthorizationCeremonyUnavailable
                return original(owner, request)

            with (
                patch.object(
                    refresh._RefreshAttempt, "_transition", refresh_receipts.execute_transition
                ),
                patch.object(LogicalRefreshSession, "read_oauth_refresh_current", lose_receipt),
                self.network(()),
                self.assertRaises(refresh.OAuthRefreshOutcomeUnknown),
            ):
                self.refresh(previous, vault)
            current = self.inspect()
            self.assertEqual(len(attempts), 1)
            self.assertEqual(current.lifecycle.state, "refreshing")
            (effect,) = (
                e
                for e in current.effects
                if e.record.payload["operation_id"] == attempts[0].payload["operation_id"]
            )
            self.assertEqual(effect.state.stage, "reserved")
            self.assertEqual(current.pointer, previous.pointer)
            self.assertEqual(self.sockets, [])
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                actual = session.authorization_ceremony_store(
                    require_parents_current=lambda *args: self.fail("Readback attempted authority"),
                    require_presenter_decision=lambda *args: self.fail(
                        "Readback attempted authority"
                    ),
                    require_coordinator_start=lambda *args: self.fail(
                        "Readback attempted authority"
                    ),
                ).get_current_operation(attempts[0].payload["operation_id"])
            self.assertIsNotNone(actual)
            self.assertEqual(actual.pointer, previous.pointer)


class SQLiteConfidentialRefreshTests(ConfidentialRefreshContract, unittest.TestCase):
    setUp = selection_fixture.SelectionFixture.sqlite_setup
    reopen = selected.storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLConfidentialRefreshTests(ConfidentialRefreshContract, unittest.TestCase):
    setUp = selection_fixture.SelectionFixture.postgres_setup
    reopen = selected.storage.PostgreSQLConversationStorageTests.reopen


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE"), "disposable Oracle required")
class OracleConfidentialRefreshTests(
    ConfidentialRefreshContract, oracle._OracleAuthorizationFixture
):
    pass


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_MYSQL_FIXTURE"), "disposable MySQL required")
class MySQLConfidentialRefreshTests(ConfidentialRefreshContract, mysql._MySQLAuthorizationFixture):
    pass


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_SQLSERVER_FIXTURE"), "disposable SQL Server required"
)
class SQLServerConfidentialRefreshTests(
    ConfidentialRefreshContract, sqlserver._SQLServerAuthorizationFixture
):
    pass
