"""Browser/callback, complete token publication, replacement and recovery scenarios."""

from __future__ import annotations

import json
import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.app.services.governance.authorizations.ceremony import discovery
from branespace.app.services.governance.authorizations.custody.pending import OAuthPrivateVault
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    SQLiteAuthorizationCeremonyStore,
)
from tests.integration.extensions.authorization.discovery import test_discovery_attempt as fixture

PendingVault = fixture.PendingVault


class OAuthCallbackExchangeTests(fixture.OAuthDiscoveryScenario, unittest.TestCase):
    def test_refresh_consent_without_a_refresh_credential_mints_no_maintenance_grant(self):
        from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
            SQLiteScopedPermissionGrantStore,
        )

        result, _ = self._exchange_case(
            {"access_token": "access.only.fixture", "token_type": "Bearer", "expires_in": 3600},
            allow_refresh=True,
        )
        self.assertEqual(result.lifecycle.state, "ready")
        with closing(connect_existing_database(database_path(self.home))) as db:
            self.assertEqual(SQLiteScopedPermissionGrantStore(db).list_active_grants(), ())

    def test_connect_entry_and_http_callback_complete_after_the_initiating_context_closes(self):
        from urllib.parse import parse_qs, urlencode, urlsplit

        from branespace.app.server.features.governance.connections.oauth import (
            AppOAuthCallbackEndpoint,
        )
        from branespace.app.services.governance.authorizations.ceremony import (
            callback as callback_attempt,
        )
        from branespace.app.services.governance.authorizations.ceremony import (
            exchange as token_attempt,
        )
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )
        from branespace.app.services.governance.authorizations.lifecycle.commands import (
            connect_from_controlling_terminal,
            inspect_oauth_operation,
        )

        from .test_http_callback import callback_client

        source, *_ = self.selected()
        vault, urls = PendingVault(), []
        token = {"access_token": "http.fixture.private", "token_type": "Bearer", "expires_in": 3600}
        context = dict(
            storage_provider=self.captured_provider(),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
            core_port=8765,
        )
        endpoint = AppOAuthCallbackEndpoint(
            storage_provider=self.captured_provider(),
            app_home=self.home,
            **{k: v for k, v in context.items() if k not in {"home", "storage_provider"}},
        )
        with (
            self.presenter(),
            self.network((*self.documents(), token)),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            patch.object(
                discovery, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                callback_attempt, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                token_attempt,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(vault),
            ),
            patch.object(
                discovery.webbrowser, "open", side_effect=lambda url, **_: urls.append(url) or True
            ),
            callback_client(endpoint) as client,
        ):
            operation_id = connect_from_controlling_terminal(
                **context,
                source_id=source.source_brane_id,
                expected_source_revision=source.revision,
            )
            before = inspect_oauth_operation(
                storage_provider=self.captured_provider(),
                home=self.home,
                operation_id=operation_id,
            )
            self.assertEqual(before["operation_stage"], "pending_callback")
            params = parse_qs(urlsplit(urls[0]).query)
            query = {
                "iss": "https://issuer.example",
                "state": params["state"][0],
                "code": "http-private-code",
            }
            path = "/api/v1/oauth/callback?" + urlencode(query)
            rejected = client.get(
                "/api/v1/oauth/callback?" + urlencode(query | {"iss": "https://other.example"})
            )
            self.assertEqual(self.inspect().callbacks, ())
            self.assertEqual(len(self.sockets), 2)
            accepted = client.get(path)
            after = inspect_oauth_operation(
                storage_provider=self.captured_provider(),
                home=self.home,
                operation_id=operation_id,
            )
            self.assertEqual(after["lifecycle_state"], "ready")
            self.assertEqual(after["outcome"], "succeeded")
            replayed = client.get(path)
            self.assertEqual(rejected.text, accepted.text)
            self.assertEqual(accepted.text, replayed.text)
            self.assertEqual(len(self.sockets), 3)
            self.assertEqual(len(self.inspect().callbacks), 1)
            self.assertEqual(len(vault.values), 1)
            for marker in (params["state"][0], "http-private-code", token["access_token"]):
                self.assertNotIn(marker, accepted.text + json.dumps(after))

    def test_reauthorization_preserves_unknown_through_denial_and_scope_change_until_success(self):
        first, vault = self._exchange_case({"access_token": "incomplete-private-access"})
        source = self.exchange_source
        self.assertEqual(first.lifecycle.state, "outcome_unknown")
        with (
            self.presenter(accept=False),
            self.assertRaises(discovery.OAuthDiscoveryDeclined),
            self.open_attempt(source, replace_existing=True),
        ):
            self.fail("Denied replacement was admitted")
        denied = self.inspect()
        self.assertEqual(denied.lifecycle.state, "outcome_unknown")
        self.assertTrue(denied.lease.unresolved)
        self.assertEqual(denied.quarantines, first.quarantines)
        changed, _ = self._exchange_case(
            {
                "access_token": "changed-private-access",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "read write",
            },
            source=source,
            vault=vault,
            replace_existing=True,
        )
        self.assertEqual(changed.lifecycle.state, "outcome_unknown")
        self.assertTrue(changed.lease.unresolved)
        self.assertEqual(len(changed.quarantines), 2)
        changed_history = self.inspect()
        final, _ = self._exchange_case(
            {
                "access_token": "repaired-private-access",
                "token_type": "Bearer",
                "expires_in": 3600,
            },
            source=source,
            vault=vault,
            replace_existing=True,
        )
        self.assertEqual(final.lifecycle.state, "ready")
        self.assertEqual(final.pointer["generation"], 3)
        self.assertEqual(final.lease.generation, 4)
        self.assertFalse(final.lease.unresolved)
        final_history = self.inspect()
        self.assertEqual(final_history.quarantines, changed_history.quarantines)
        self.assertEqual(final_history.operations[0], first.operations[0])
        self.assertEqual(final.initial_operation_id, first.initial_operation_id)

    def test_malformed_token_response_retains_unknown_owner_and_never_retries(self):
        result, vault = self._exchange_case(
            {"access_token": "private.ambiguous", "token_type": "Bearer", "expires_in": "3600"}
        )
        self.assertEqual(result.lifecycle.state, "outcome_unknown")
        self.assertTrue(result.lease.unresolved)
        self.assertEqual(
            result.lease.operation_id, result.operations[-1].record.payload["operation_id"]
        )
        self.assertEqual(result.effects[-1].trace["terminal_state"], "outcome_unknown")
        self.assertEqual(result.custody[-1].state.status, "quarantined")
        self.assertEqual(len(vault.values), 1)
        self.assertIsNone(result.pointer)
        self.assertEqual(result.validations, ())

    def test_lost_vault_write_acknowledgement_retains_the_candidate_and_unknown_owner(self):
        class LostWriteVault(PendingVault):
            credential_writes = 0

            def store_secret(self, ref, value):
                super().store_secret(ref, value)
                if ".credential." in ref.name:
                    self.credential_writes += 1
                    raise RuntimeError("synthetic vault acknowledgement lost")

        result, vault = self._exchange_case(
            {
                "access_token": "private.uncertain",
                "refresh_token": "private.refresh",
                "token_type": "Bearer",
                "expires_in": 3600,
            },
            vault=LostWriteVault(),
        )
        self.assertEqual(result.lifecycle.state, "outcome_unknown")
        self.assertTrue(result.lease.unresolved)
        self.assertEqual(vault.credential_writes, 1)
        self.assertEqual(len(vault.values), 2)
        self.assertIsNotNone(result.quarantines[-1]["candidate_metadata"])
        self.assertIsNone(result.pointer)
        self.assertEqual(result.validations, ())

    def test_recovery_finishes_only_the_saved_eligible_publication_without_network(self):
        self.assert_recovery()

    def test_recovery_publishes_the_eligible_replacement_over_its_exact_old_pointer(self):
        self.assert_recovery(replace_existing=True)

    def test_eligible_local_recovery_can_finish_after_the_closed_exchange_deadline(self):
        self.assert_recovery(after_deadline=True)

    def test_recovery_settles_an_already_published_bundle_without_provider_or_credential_read(self):
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )
        from branespace.app.services.governance.authorizations.lifecycle import reconciliation

        class SimulatedProcessExit(BaseException):
            pass

        vault = PendingVault()
        with (
            patch.object(
                SQLiteAuthorizationCeremonyStore,
                "settle_published",
                side_effect=SimulatedProcessExit,
            ),
            self.assertRaises(SimulatedProcessExit),
        ):
            self._exchange_case(
                {
                    "access_token": "published.before.exit.fixture",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
                vault=vault,
            )
        interrupted = self.inspect()
        self.assertIsNotNone(interrupted.pointer)
        self.assertEqual(interrupted.operations[-1].state.stage, "exchanging")
        with (
            patch.object(
                reconciliation,
                "resume_saved_attempt",
                side_effect=AssertionError("published recovery loaded provider"),
            ),
            patch.object(
                OAuthCredentialVault,
                "read_candidate",
                side_effect=AssertionError("published recovery read credential"),
            ),
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("published recovery used network")
            ),
        ):
            result = reconciliation.reconcile_oauth_operation(
                storage_provider=self.captured_provider(),
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                core_port=8765,
                operation_id=interrupted.operations[-1].record.payload["operation_id"],
            )
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(result.pointer, interrupted.pointer)
        self.assertEqual(result.binding, interrupted.binding)
        self.assertEqual(result.pointer_revision, interrupted.pointer_revision)
        self.assertEqual(len(vault.values), 1)

    def test_recovery_closes_a_pending_callback_without_reopening_browser_or_network(self):
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )
        from branespace.app.services.governance.authorizations.lifecycle import reconciliation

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
        with (
            patch.object(
                reconciliation,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(vault),
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("local closure used network")),
            patch.object(
                discovery.webbrowser,
                "open",
                side_effect=AssertionError("local closure opened browser"),
            ),
        ):
            result = reconciliation.reconcile_oauth_operation(
                storage_provider=self.captured_provider(),
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                core_port=8765,
                operation_id=attempt.operation_id,
            )
        self.assertEqual(result.lifecycle.state, "absent")
        self.assertEqual(result.operations[-1].state.outcome, "no_effect")
        self.assertEqual(vault.values, {})

    def test_recovery_preserves_an_interrupted_dispatched_exchange_as_unknown(self):
        from branespace.app.services.governance.authorizations.ceremony import (
            exchange as token_attempt,
        )
        from branespace.app.services.governance.authorizations.lifecycle import reconciliation

        class SimulatedProcessExit(BaseException):
            pass

        vault = PendingVault()
        with (
            patch.object(
                token_attempt.OAuthTokenHttpTransport, "post_once", side_effect=SimulatedProcessExit
            ),
            self.assertRaises(SimulatedProcessExit),
        ):
            self._exchange_case(
                {"access_token": "unused.fixture", "token_type": "Bearer", "expires_in": 3600},
                vault=vault,
            )
        interrupted = self.inspect()
        self.assertTrue(interrupted.effects[-1].state.dispatched)
        self.assertEqual(interrupted.validations, ())
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("unknown recovery retried network")
        ):
            result = reconciliation.reconcile_oauth_operation(
                storage_provider=self.captured_provider(),
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                core_port=8765,
                operation_id=interrupted.operations[-1].record.payload["operation_id"],
            )
        self.assertEqual(result.lifecycle.state, "outcome_unknown")
        self.assertTrue(result.lease.unresolved)
        self.assertIsNone(result.pointer)
        self.assertEqual(result.custody[-1].state.status, "quarantined")
        self.assertEqual(result.operations[-1].state.outcome, "outcome_unknown")
        self.assertEqual(len(vault.values), 1)

    def test_browser_cancellation_proves_pending_deletion_before_restoring_absent(self):
        source, *_ = self.selected()
        vault = PendingVault()
        with (
            self.presenter(),
            self.network(),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            patch.object(
                discovery, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(discovery.webbrowser, "open", return_value=True) as browser,
            self.open_attempt(source) as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=False)
            attempt.start_browser()
            attempt.cancel_pending()
        current = self.inspect()
        self.assertEqual(current.lifecycle.state, "absent")
        self.assertEqual(current.operations[-1].state.outcome, "no_effect")
        self.assertEqual(current.custody[-1].state.status, "proven_deleted")
        self.assertEqual(vault.values, {})
        browser.assert_called_once()
        self.assertEqual(current.effects[-1].trace["terminal_state"], "succeeded")
