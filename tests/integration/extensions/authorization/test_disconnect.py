"""Local complete-inventory disconnect through the actual host entry and journal."""

import unittest
from unittest.mock import patch

from branespace.app.services.authorizations import credential_custody
from branespace.app.services.authorizations import discovery_attempt as discovery
from branespace.app.services.authorizations.disconnect_attempt import (
    OAuthDisconnectUnavailable,
    disconnect_oauth_authorization,
)
from branespace.app.services.authorizations.private_custody import OAuthPrivateVault
from tests.integration.extensions.authorization.test_discovery_attempt import (
    OAuthDiscoveryScenario,
    PendingVault,
)


class OAuthDisconnectTests(OAuthDiscoveryScenario, unittest.TestCase):
    def test_connection_deletion_waits_for_proven_oauth_cleanup(self):
        from contextlib import closing

        from branespace.app.services.connections.commands import (
            ConnectionCommandError,
            delete_connection,
        )
        from branespace.data_layer.sqlite.connections.store import SQLiteConnectionStore
        from branespace.data_layer.sqlite.database.manager import (
            connect_existing_database,
            database_path,
        )

        _, vault = self._exchange_case(
            {
                "access_token": "connection.deletion.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            }
        )
        original, calls = vault.delete_secret, []

        def uncertain(ref):
            calls.append(ref)
            original(ref)
            raise RuntimeError("synthetic lost cleanup reply")

        with (
            patch.object(credential_custody, "default_secret_vault_registry", return_value=vault),
            patch.object(vault, "delete_secret", side_effect=uncertain),
        ):
            with self.assertRaises(ConnectionCommandError):
                delete_connection(
                    home=self.home,
                    connection_id=self.connection.connection_id,
                    command_origin="local.cli",
                )
            with closing(connect_existing_database(database_path(self.home))) as db:
                self.assertEqual(
                    SQLiteConnectionStore(db).get(self.connection.connection_id).status.value,
                    "active",
                )
            self.assertTrue(self.inspect().disconnect_requested)
            result = delete_connection(
                home=self.home,
                connection_id=self.connection.connection_id,
                command_origin="local.cli",
            )
        self.assertEqual(result.status, "deleted")
        self.assertEqual(self.inspect().lifecycle.state, "disconnected")
        self.assertEqual(len(calls), 1)
        self.assertEqual(vault.values, {})

    def disconnect(self, vault):
        with patch.object(credential_custody, "default_secret_vault_registry", return_value=vault):
            return disconnect_oauth_authorization(
                home=self.home, connection_id=self.connection.connection_id
            )

    def test_uncertain_deletion_keeps_the_same_operation_and_proves_absence_on_resume(self):
        before, vault = self._exchange_case(
            {
                "access_token": "access.cleanup.uncertain.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            }
        )
        original, calls = vault.delete_secret, []

        def uncertain(ref):
            calls.append(ref)
            original(ref)
            raise RuntimeError("synthetic lost local deletion reply")

        with patch.object(vault, "delete_secret", side_effect=uncertain):
            partial = self.disconnect(vault)
            result = self.disconnect(vault)
        self.assertTrue(partial.disconnect_requested)
        self.assertIsNone(partial.pointer)
        self.assertEqual(partial.operations[-1].state.stage, "disconnecting")
        self.assertIsNone(partial.disconnects[-1].proof)
        self.assertEqual(result.lifecycle.state, "disconnected")
        self.assertEqual(partial.operations[-1].record, result.operations[-1].record)
        self.assertEqual(result.lease.generation, before.lease.generation + 1)
        self.assertEqual(len(calls), 1)

    def test_pending_callback_is_closed_locally_before_the_new_disconnect_lease(self):
        source, *_ = self.selected()
        vault = PendingVault()
        with (
            self.presenter(),
            self.network(),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            patch.object(
                discovery, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(discovery.webbrowser, "open", return_value=True),
            self.open_attempt(source) as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=False)
            attempt.start_browser()
        self.assertEqual(self.inspect().operations[-1].state.stage, "pending_callback")
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("pending disconnect used network")
        ):
            result = self.disconnect(vault)
        self.assertEqual(result.lifecycle.state, "disconnected")
        self.assertEqual(result.operations[-2].state.outcome, "no_effect")
        self.assertEqual(vault.values, {})
        self.assertTrue(all(c.state.status == "proven_deleted" for c in result.custody))

    def test_disconnect_during_a_live_exchange_fences_publication_and_retains_its_returned_bundle(
        self,
    ):
        vault, requests = PendingVault(), []
        original = vault.store_secret

        def store(ref, value):
            if ".credential." in ref.name:
                pending = self.disconnect(vault)
                requests.append(pending)
                self.assertTrue(pending.disconnect_requested)
                self.assertEqual(pending.operations[-1].state.stage, "exchanging")
                self.assertIsNone(pending.disconnects[-1].retirement)
            original(ref, value)

        with patch.object(vault, "store_secret", side_effect=store):
            unknown, _ = self._exchange_case(
                {
                    "access_token": "access.disconnect.race.fixture",
                    "refresh_token": "refresh.disconnect.race.fixture",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
                vault=vault,
            )
        self.assertTrue(requests)
        self.assertEqual(unknown.lifecycle.state, "outcome_unknown")
        self.assertTrue(unknown.lease.unresolved)
        self.assertIsNone(unknown.pointer)
        self.assertEqual(len(vault.values), 2)
        result = self.disconnect(vault)
        self.assertEqual(result.lifecycle.state, "disconnected")
        self.assertEqual(result.operations[-2].state.outcome, "outcome_unknown")
        self.assertEqual(result.disconnects[-1].request, requests[0].disconnects[-1].request)
        self.assertEqual(vault.values, {})

    def test_disconnect_fences_use_before_deletion_and_proves_the_complete_inventory(self):
        before, vault = self._exchange_case(
            {
                "access_token": "access.disconnect.fixture",
                "refresh_token": "refresh.disconnect.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            },
            allow_refresh=True,
        )
        connection_id = before.operations[0].record.payload["connection_id"]
        expected = (before.authorization_id, before.lifecycle.revision, before.lease.generation)
        for stale in (
            (expected[0], expected[1] - 1, expected[2]),
            (expected[0], expected[1], expected[2] - 1),
        ):
            with self.assertRaises(OAuthDisconnectUnavailable):
                disconnect_oauth_authorization(
                    home=self.home, connection_id=connection_id, expected_authorization=stale
                )
            self.assertEqual(self.inspect(), before)
        deleted, original = [], vault.delete_secret

        def delete(ref):
            current = self.inspect()
            self.assertTrue(current.disconnect_requested)
            self.assertIsNone(current.pointer)
            self.assertIsNone(current.binding)
            self.assertEqual(current.operations[-1].state.stage, "disconnecting")
            self.assertEqual(current.lifecycle.state, "ready")
            self.assertTrue(
                all(
                    c.state.status in ("deletion_pending", "proven_deleted")
                    for c in current.custody
                )
            )
            deleted.append(ref)
            original(ref)

        with (
            patch.object(credential_custody, "default_secret_vault_registry", return_value=vault),
            patch.object(vault, "delete_secret", side_effect=delete),
            patch.object(
                vault, "read_secret", side_effect=AssertionError("disconnect read credential")
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("disconnect used network")),
        ):
            result = disconnect_oauth_authorization(
                home=self.home, connection_id=connection_id, expected_authorization=expected
            )
            again = disconnect_oauth_authorization(home=self.home, connection_id=connection_id)
            with self.assertRaises(OAuthDisconnectUnavailable):
                disconnect_oauth_authorization(
                    home=self.home, connection_id=connection_id, expected_authorization=expected
                )
        self.assertEqual(result, again)
        self.assertEqual(result.lifecycle.state, "disconnected")
        self.assertFalse(result.disconnect_requested)
        self.assertIsNone(result.lease.operation_id)
        self.assertEqual(result.operations[-1].state.outcome, "succeeded")
        self.assertIsNotNone(result.disconnects[-1].proof)
        self.assertTrue(all(c.state.status == "proven_deleted" for c in result.custody))
        self.assertEqual(vault.values, {})
        self.assertEqual(len(deleted), 1)
        self.assertEqual(result.binding_revision, before.binding_revision + 1)
        self.assertEqual(result.pointer_revision, before.pointer_revision + 1)

    def test_disconnect_removes_superseded_generations_and_a_new_ceremony_uses_fresh_coordinates(
        self,
    ):
        initial, vault = self._exchange_case(
            {
                "access_token": "first.generation.fixture",
                "refresh_token": "first.refresh.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            }
        )
        replaced, _ = self._exchange_case(
            {
                "access_token": "second.generation.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            },
            vault=vault,
            source=self.exchange_source,
            replace_existing=True,
        )
        self.assertEqual(len(vault.values), 2)
        self.assertEqual(replaced.binding["generation"], initial.binding["generation"] + 1)
        self.assertIn("superseded_unretired", {c.state.status for c in replaced.custody})
        disconnected = self.disconnect(vault)
        self.assertEqual(disconnected.lifecycle.state, "disconnected")
        self.assertEqual(vault.values, {})
        self.assertEqual(len(disconnected.custody), len(replaced.custody))
        restored, _ = self._exchange_case(
            {
                "access_token": "third.generation.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
            },
            vault=vault,
            source=self.exchange_source,
            replace_existing=True,
        )
        self.assertEqual(restored.lifecycle.state, "ready")
        self.assertEqual(restored.binding["generation"], replaced.binding["generation"] + 1)
        self.assertGreater(restored.pointer_revision, disconnected.pointer_revision)
        self.assertEqual(len(vault.values), 1)
