"""Selected HTTP disconnect and connection deletion retain canonical vault custody."""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.server.features.governance.connections.oauth import AppOAuthCallbackEndpoint
from branespace.app.services.governance.authorizations.ceremony import exchange
from branespace.app.services.governance.authorizations.custody import credentials
from branespace.app.services.governance.authorizations.lifecycle import disconnect
from branespace.app.services.governance.connections.lifecycle import commands
from branespace.data_layer.authorization_journal.ceremonies import AuthorizationCeremonyJournal
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.extensions.authorization.lifecycle.test_http_callback import callback_client
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)
from tests.support.http.fakes import FakeAuthorityVerifier


class DisconnectContract(CallbackRecoveryFixture):
    @contextmanager
    def ready(self):
        with self.pending_callback() as (query, uri, vault):
            with self.callback_context(query, uri) as (attempt, validated):
                completed = exchange.exchange_authorization_code(attempt, validated)
            with patch.object(credentials, "default_secret_vault_registry", return_value=vault):
                yield completed, vault

    def delete(self, provider=None):
        return commands.delete_connection(
            home=self.home,
            connection_id=self.connection.connection_id,
            command_origin="local.cli",
            storage_provider=self.reopen() if provider is None else provider,
        )

    def disconnect(self, **extra):
        return disconnect.disconnect_oauth_authorization(
            home=self.home,
            connection_id=self.connection.connection_id,
            storage_provider=self.reopen(),
            **extra,
        )

    def connection_record(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.connections.get(self.connection.connection_id)

    def test_http_disconnect_then_connection_deletion_reopens_complete_custody(self):
        with self.ready() as (before, vault):
            endpoint = AppOAuthCallbackEndpoint(
                storage_provider=self.reopen(),
                app_home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                core_port=8765,
            )
            with (
                patch(
                    "socket.getaddrinfo",
                    side_effect=AssertionError("local cleanup made a network request"),
                ),
                callback_client(endpoint, FakeAuthorityVerifier()) as client,
            ):
                path = f"/api/v1/connections/{self.connection.connection_id}/oauth"
                headers = {"Authorization": "Bearer fixture"}
                status = client.get(path, headers=headers)
                self.assertEqual(status.status_code, 200)
                self.assertEqual(status.json()["lifecycle_state"], "ready")
                response = client.post(
                    path + "/actions/disconnect",
                    headers=headers,
                    json={
                        "authorization_id": before.authorization_id,
                        "expected_authorization_revision": before.lifecycle.revision,
                        "expected_lease_generation": before.lease.generation,
                    },
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["lifecycle_state"], "disconnected")
                self.assertFalse(response.json()["disconnect_pending"])
                self.assertEqual(response.headers["cache-control"], "no-store")
            current = self.inspect()
            self.assertIsNone(current.pointer)
            self.assertIsNone(current.binding)
            self.assertIsNone(current.lease.operation_id)
            self.assertTrue(all(c.state.status == "proven_deleted" for c in current.custody))
            self.assertIsNotNone(current.disconnects[-1].proof)
            self.assertEqual(vault.values, {})
            self.assertEqual(self.delete().status, "deleted")
            self.assertEqual(self.connection_record().status.value, "deleted")
            self.assertTrue(self.delete().already_deleted)
            self.assertEqual(self.inspect(), current)

    def test_uncertain_vault_delete_resumes_same_operation_before_connection_deletion(self):
        with self.ready() as (before, vault):
            calls = []
            original = vault.delete_secret

            def uncertain(ref):
                calls.append(ref)
                original(ref)
                raise RuntimeError("synthetic_delete_ack_lost")

            with patch.object(vault, "delete_secret", side_effect=uncertain):
                with self.assertRaises(commands.ConnectionCommandError):
                    self.delete()
                pending = self.inspect()
                self.assertTrue(pending.disconnect_requested)
                self.assertIsNone(pending.pointer)
                self.assertIsNone(pending.disconnects[-1].proof)
                self.assertEqual(self.connection_record().status.value, "active")
                self.assertEqual(self.delete().status, "deleted")
            current = self.inspect()
            self.assertEqual(current.lifecycle.state, "disconnected")
            self.assertEqual(pending.operations[-1].record, current.operations[-1].record)
            self.assertEqual(len(calls), 1)
            self.assertEqual(vault.values, {})

    def test_pending_browser_custody_closes_locally_before_deletion(self):
        with self.pending_callback() as (query, uri, vault):
            before = self.inspect()
            with patch.object(credentials, "default_secret_vault_registry", return_value=vault):
                self.assertEqual(self.delete().status, "deleted")
            current = self.inspect()
            self.assertEqual(current.lifecycle.state, "disconnected")
            self.assertEqual(len(self.sockets), 2)
            self.assertFalse(current.callbacks)
            self.assertEqual(current.operations[0].record, before.operations[0].record)
            self.assertEqual(vault.values, {})

    @contextmanager
    def lost_disconnect_acknowledgement(self, method):
        provider = self.reopen()
        lose = [False]
        original = getattr(AuthorizationCeremonyJournal, method)

        def changed(store, **kwargs):
            result = original(store, **kwargs)
            lose[0] = True
            return result

        class Faulted:
            @contextmanager
            def session(inner, **kwargs):
                with provider.session(**kwargs) as session:
                    transaction = session.transaction

                    @contextmanager
                    def commit():
                        with transaction() as scope:
                            yield scope
                        if lose[0]:
                            lose[0] = False
                            raise TransactionCommitOutcomeUnknownError(
                                "synthetic_disconnect_ack_lost"
                            )

                    with patch.object(session, "transaction", commit):
                        yield session

        with patch.object(AuthorizationCeremonyJournal, method, changed):
            yield Faulted()

    def test_disconnect_intent_acknowledgement_loss_retains_credentials_until_explicit_retry(self):
        with self.ready() as (before, vault):
            secrets = dict(vault.values)
            with (
                self.lost_disconnect_acknowledgement("request_disconnect") as provider,
                self.assertRaises(commands.ConnectionCommandOutcomeUnknown),
            ):
                self.delete(provider)
            pending = self.inspect()
            self.assertTrue(pending.disconnect_requested)
            self.assertIsNone(pending.disconnects[-1].retirement)
            self.assertEqual(pending.pointer, before.pointer)
            self.assertEqual(vault.values, secrets)
            self.assertEqual(self.connection_record().status.value, "active")
            self.assertEqual(self.delete().status, "deleted")
            current = self.inspect()
            self.assertEqual(current.disconnects[-1].request, pending.disconnects[-1].request)
            self.assertEqual(current.lifecycle.state, "disconnected")
            self.assertEqual(vault.values, {})
            self.assertEqual(len(self.sockets), 3)

    def test_disconnect_settlement_acknowledgement_loss_preserves_proof_before_tombstone(self):
        with self.ready() as (before, vault):
            with patch.object(vault, "delete_secret", wraps=vault.delete_secret) as erased:
                with (
                    self.lost_disconnect_acknowledgement("settle_disconnect") as provider,
                    self.assertRaises(commands.ConnectionCommandOutcomeUnknown),
                ):
                    self.delete(provider)
                settled = self.inspect()
                self.assertEqual(settled.lifecycle.state, "disconnected")
                self.assertIsNotNone(settled.disconnects[-1].proof)
                self.assertEqual(self.connection_record().status.value, "active")
                self.assertEqual(self.delete().status, "deleted")
                self.assertEqual(erased.call_count, 1)
            self.assertEqual(self.inspect(), settled)
            self.assertEqual(vault.values, {})
            self.assertEqual(len(self.sockets), 3)

    def test_stale_operator_revision_never_starts_cleanup(self):
        with self.ready() as (before, vault):
            secrets = dict(vault.values)
            with self.assertRaises(disconnect.OAuthDisconnectUnavailable):
                self.disconnect(
                    expected_authorization=(
                        before.authorization_id,
                        before.lifecycle.revision + 1,
                        before.lease.generation,
                    )
                )
            self.assertEqual(self.inspect(), before)
            self.assertEqual(vault.values, secrets)
            self.assertEqual(self.connection_record().status.value, "active")


class SQLiteDisconnectTests(DisconnectContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLDisconnectTests(DisconnectContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen


class SQLiteTypedDisconnectTests(DisconnectContract, TypedSelectionFixture, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    arrange = TypedSelectionFixture.arrange
    reopen = storage.SQLiteConversationStorageTests.reopen
    consumer_class = "typed_capability"


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTypedDisconnectTests(DisconnectContract, TypedSelectionFixture, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    arrange = TypedSelectionFixture.arrange
    reopen = storage.PostgreSQLConversationStorageTests.reopen
    consumer_class = "typed_capability"
