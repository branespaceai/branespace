"""Browser/callback, complete token publication, replacement and recovery scenarios."""

from __future__ import annotations

import json
import time
import unittest
from contextlib import closing, nullcontext
from unittest.mock import patch

from branespace.app.services.governance.authorizations.ceremony import discovery
from branespace.app.services.governance.authorizations.custody.pending import OAuthPrivateVault
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.integration.extensions.authorization.discovery import test_discovery_attempt as fixture

PendingVault = fixture.PendingVault


class OAuthCallbackExchangeTests(fixture.OAuthDiscoveryScenario, unittest.TestCase):
    def test_unnamed_request_publishes_the_large_provider_selected_grant(self):
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
            maintenance_scope,
        )

        original_registration = self.registration_command

        def unnamed_registration():
            commands, source, arguments = original_registration()
            arguments["fields"].update(default_scopes=[], allowed_scopes=[])
            return commands, source, arguments

        scopes = [f"resource{i:03}:read" for i in range(200)]
        with patch.object(self, "registration_command", side_effect=unnamed_registration):
            result, _ = self._exchange_case(
                {
                    "access_token": "fixture-user:fixture-grant:fixture-access",
                    "refresh_token": "fixture-user:fixture-grant:fixture-refresh",
                    "token_type": "bearer",
                    "expires_in": 3600,
                    "scope": " ".join(scopes),
                },
                allow_refresh=True,
            )
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(list(result.approvals[-1].payload["parents"]["requested_scopes"]), [])
        self.assertEqual(list(result.binding["granted_scopes"]), scopes)
        authority = maintenance_scope(binding=result.binding, approval=result.approvals[-1])
        self.assertEqual(list(authority["granted_scopes"]), scopes)
        self.assertIsNotNone(result.pointer)
        self.assertEqual(result.quarantines, ())

    def test_refresh_grant_uses_only_the_proven_generation_and_actual_granted_scope(self):
        from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
            SQLiteScopedPermissionGrantStore,
        )
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
            maintenance_scope,
            refresh_grant_key,
        )

        result, _ = self._exchange_case(
            {
                "access_token": "access.maintenance.fixture",
                "refresh_token": "refresh.maintenance.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "read",
            },
            allow_refresh=True,
        )
        authority = maintenance_scope(binding=result.binding, approval=result.approvals[-1])
        key = refresh_grant_key(authority)
        self.assertEqual(tuple(authority["granted_scopes"]), ("read",))
        self.assertEqual(authority["generation"], result.binding["generation"])
        self.assertNotIn("initiator", authority)
        self.assertNotIn("operation_id", authority)
        with closing(connect_existing_database(database_path(self.home))) as db:
            grants = SQLiteScopedPermissionGrantStore(db)
            record, revision = grants.get_current_with_event_revision(**key)
            self.assertEqual(record.status.value, "active")
            self.assertEqual(record.authority_scope, authority)
            self.assertIsInstance(revision, int)
            self.assertEqual(len(grants.list_active_grants()), 1)
            ScopedPermissionGrantService(
                grants=grants, events=SQLiteEventStore(db), transactions=SQLiteUnitOfWork(db)
            ).revoke(**key, actor_id="local.node.operator")
            revoked, revoked_revision = grants.get_current_with_event_revision(**key)
            self.assertEqual(revoked.status.value, "revoked")
            self.assertGreater(revoked_revision, revision)
        self.assertEqual(self.inspect(), result)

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

    def test_browser_launch_persists_pending_state_before_releasing_the_exact_url(self):
        from urllib.parse import parse_qs, urlencode, urlsplit

        from branespace.app.services.governance.authorizations.ceremony import (
            callback as callback_attempt,
        )

        source, *_ = self.selected()
        vault, urls = PendingVault(), []

        def launch(url, **kwargs):
            current = self.inspect()
            self.assertEqual(current.approvals[-1].payload["state"], "consumed")
            self.assertEqual(current.effects[-1].state.stage, "dispatched")
            self.assertEqual(current.custody[-1].state.status, "written")
            self.assertEqual(len(vault.values), 1)
            urls.append(url)
            return True

        with (
            self.presenter(),
            self.network(),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            patch.object(
                discovery, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(discovery.webbrowser, "open", side_effect=launch),
            self.open_attempt(source) as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=True)
            self.assertEqual(attempt.start_browser(), attempt.operation_id)
            current = self.inspect()
            self.assertEqual(current.operations[-1].state.stage, "pending_callback")
            self.assertEqual(current.effects[-1].trace["terminal_state"], "succeeded")
            self.assertEqual(len(urls), 1)
            query = parse_qs(urlsplit(urls[0]).query, keep_blank_values=True)
            self.assertEqual(query["resource"], ["https://mcp.example/mcp"])
            self.assertEqual(query["code_challenge_method"], ["S256"])
            self.assertEqual(len(query["state"][0]), 43)
            pending = current.effects[-1].pending
        reopened = self.inspect()
        self.assertEqual(reopened.effects[-1].pending, pending)
        self.assertEqual(reopened.custody[-1].state.status, "written")
        material = OAuthPrivateVault(vault).read_pending(
            connection_id=self.connection.connection_id,
            pending=pending,
            require_current=lambda: None,
        )
        material.require_pending(pending)
        material.close()
        # A new coordinator joins the saved consent and vault material. Approval
        # expiry affects consumption, not a callback inside the pending lifetime.
        callback_time = time.time_ns() + 121_000_000_000
        with (
            patch.object(
                callback_attempt, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(callback_attempt.time, "time_ns", return_value=callback_time),
            patch("socket.getaddrinfo", side_effect=AssertionError("callback did DNS")),
            callback_attempt.open_oauth_callback(
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                core_port=8765,
                query=urlencode(
                    {
                        "iss": "https://issuer.example",
                        "state": query["state"][0],
                        "code": "reopened-private-code",
                    }
                ).encode(),
                callback_uri=query["redirect_uri"][0],
            ) as (resumed, validated),
        ):
            self.assertEqual(resumed.operation_id, attempt.operation_id)
            self.assertEqual(self.inspect().callbacks[-1], validated.admission)
            resumed.cancel_pending()
        self.assertEqual(self.inspect().lifecycle.state, "absent")
        self.assertEqual(vault.values, {})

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
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
            core_port=8765,
        )
        endpoint = AppOAuthCallbackEndpoint(
            app_home=self.home, **{k: v for k, v in context.items() if k != "home"}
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
            before = inspect_oauth_operation(home=self.home, operation_id=operation_id)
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
            after = inspect_oauth_operation(home=self.home, operation_id=operation_id)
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

    def test_second_review_preserves_the_proof_and_consumes_separate_consent(self):
        source, *_ = self.selected()
        with (
            self.presenter(),
            self.network(),
            patch.object(discovery, "review_oauth_ceremony", return_value=True, create=True),
            self.open_attempt(source) as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            proof = attempt.issuer_selection_proof
            approved = attempt.approve_ceremony(allow_refresh=True)
            current = self.inspect()
            self.assertEqual(current.operations[-1].state.stage, "ceremony_approval")
            self.assertEqual(len(current.approvals), 2)
            self.assertEqual(
                [a.payload["state"] for a in current.approvals], ["consumed", "approved"]
            )
            self.assertEqual(approved, current.approvals[-1])
            self.assertEqual(approved.payload["parents"]["issuer_selection_digest"], proof.digest)
            self.assertTrue(approved.payload["parents"]["allow_refresh"])
            self.assertEqual(len(self.sockets), 2)
        reopened = self.inspect()
        self.assertEqual(reopened.lifecycle.state, "absent")
        self.assertEqual(reopened.approvals[-1].payload["state"], "invalidated")

    def test_callback_exchange_publishes_one_complete_bundle_and_does_not_replay(self):
        from urllib.parse import parse_qs, urlencode, urlsplit

        from branespace.app.services.governance.authorizations.ceremony import (
            exchange as token_attempt,
        )
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )

        source, *_ = self.selected()
        vault, urls = PendingVault(), []
        token = {
            "access_token": "fixture-user:fixture-grant:fixture-secret",
            "refresh_token": "refresh.fixture.private",
            "token_type": "Bearer",
            "expires_in": 3600,
            "provider_extension": "discard-private-extension",
        }
        with (
            self.presenter(),
            self.network((*self.documents(), token)),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            patch.object(
                discovery, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                token_attempt,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(vault),
            ),
            patch.object(
                discovery.webbrowser, "open", side_effect=lambda url, **_: urls.append(url) or True
            ),
            self.open_attempt(source) as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=False)
            attempt.start_browser()
            params = parse_qs(urlsplit(urls[0]).query)
            validated = attempt.accept_callback(
                query=urlencode(
                    {
                        "iss": "https://issuer.example",
                        "state": params["state"][0],
                        "code": "private-code-for-exchange",
                    }
                ).encode(),
                callback_uri=params["redirect_uri"][0],
            )
            result = token_attempt.exchange_authorization_code(attempt, validated)
            self.assertEqual(result.lifecycle.state, "ready")
            self.assertEqual(result.operations[-1].state.outcome, "succeeded")
            self.assertIsNone(result.lease.operation_id)
            self.assertEqual(
                result.pointer["validation_fact_digest"], result.validations[-1].digest
            )
            self.assertEqual(
                [c.state.status for c in result.custody], ["proven_deleted", "current"]
            )
            self.assertEqual(len(vault.values), 1)
            self.assertEqual(len(self.sockets), 3)
            self.assertEqual(self.sockets[-1][0].source_uri, "https://issuer.example/token")
            wire = self.sockets[-1][1].sent
            self.assertEqual(len(wire), 1)
            header, body = wire[0].split(b"\r\n\r\n", 1)
            self.assertNotIn(b"Authorization:", header)
            form = parse_qs(body.decode())
            self.assertEqual(
                set(form),
                {"grant_type", "code", "code_verifier", "redirect_uri", "client_id", "resource"},
            )
            self.assertEqual(form["resource"], ["https://mcp.example/mcp"])
            self.assertEqual(form["code"], ["private-code-for-exchange"])
            self.assertEqual(len(form["code_verifier"][0]), 43)
            with self.assertRaises(token_attempt.OAuthTokenAttemptUnavailable):
                token_attempt.exchange_authorization_code(attempt, validated)
            self.assertEqual(len(self.sockets), 3)
        self.assertEqual(self.inspect(), result)
        with closing(connect_existing_database(database_path(self.home))) as db:
            persisted = json.dumps(
                [to_json_compatible(e.payload) for e in SQLiteEventStore(db).list_events()]
            )
        for marker in (
            *token.values(),
            "private-code-for-exchange",
            params["state"][0],
            form["code_verifier"][0],
        ):
            if type(marker) is str and marker != "Bearer":
                self.assertNotIn(marker, persisted)

    def test_reauthorization_cancellation_preserves_ready_then_replacement_advances_generation(
        self,
    ):
        first, vault = self._exchange_case(
            {
                "access_token": "first-private-access",
                "refresh_token": "first-private-refresh",
                "token_type": "Bearer",
                "expires_in": 3600,
            }
        )
        source = self.exchange_source
        with (
            self.presenter(),
            self.network(),
            self.open_attempt(source, replace_existing=True) as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
        cancelled = self.inspect()
        self.assertEqual(cancelled.lifecycle.state, "ready")
        self.assertEqual(cancelled.pointer, first.pointer)
        self.assertEqual(cancelled.binding, first.binding)
        self.assertEqual(cancelled.lease.generation, 2)
        self.assertIsNone(cancelled.lease.operation_id)
        second, _ = self._exchange_case(
            {
                "access_token": "second-private-access",
                "token_type": "Bearer",
                "expires_in": 3600,
            },
            source=source,
            vault=vault,
            replace_existing=True,
        )
        self.assertEqual(second.lifecycle.state, "ready")
        self.assertEqual(second.authorization_id, first.authorization_id)
        self.assertEqual(second.pointer["generation"], 2)
        self.assertEqual(second.lease.generation, 3)
        self.assertEqual((second.binding_revision, second.pointer_revision), (2, 2))
        self.assertEqual(second.custody[1].state.status, "superseded_unretired")
        candidate = second.validations[-1].payload["candidate_metadata"]
        self.assertFalse(candidate["refresh_available"])
        self.assertEqual(second.validations[-1].payload["expected_credential_revision"], 1)
        self.assertNotEqual(second.pointer["binding_digest"], first.pointer["binding_digest"])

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
        self.assertEqual(final.quarantines, changed.quarantines)
        self.assertEqual(final.operations[0], first.operations[0])

    def test_resource_readiness_rechecks_parents_and_expiry_without_secrets_or_network(self):
        from types import SimpleNamespace

        from branespace.app.services.governance.authorizations.lifecycle import (
            readiness as resource_authorization,
        )
        from tests.support.connections.fixtures import last_event_sequence

        result, vault = self._exchange_case(
            {
                "access_token": "readiness.fixture.private",
                "token_type": "Bearer",
                "expires_in": 3600,
            }
        )
        origin = self.resolve(self.exchange_source).origin
        selection = SimpleNamespace(
            source_binding=origin.source.binding,
            endpoint_projection=origin.endpoint_projection,
            connection_id=origin.connection_id,
            connection_binding_digest=origin.connection_digest,
            connection_revision=origin.connection_revision,
        )
        args = dict(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
            selection=selection,
        )
        before = last_event_sequence(self.home)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("readiness did DNS")),
            patch.object(
                vault, "read_secret", side_effect=AssertionError("readiness opened credentials")
            ),
        ):
            observed = resource_authorization.resolve_oauth_mcp_authorization(**args)
            self.assertEqual(observed.snapshot, result)
            self.assertEqual(
                observed, resource_authorization.resolve_oauth_mcp_authorization(**args)
            )
            self.assertEqual(
                observed.commitments["authorization_binding_digest"],
                result.pointer["binding_digest"],
            )
            self.assertEqual(observed.recipient["revision"], 1)
            selection.connection_revision += 1
            with self.assertRaises(ValueError):
                resource_authorization.resolve_oauth_mcp_authorization(**args)
            selection.connection_revision -= 1
            expiry = observed.metadata.payload["expires_at_epoch_ms"]
            with patch.object(
                resource_authorization.time, "time_ns", return_value=(expiry - 1) * 1_000_000
            ):
                with self.assertRaises(ValueError):
                    resource_authorization.resolve_oauth_mcp_authorization(**args)
                self.assertEqual(
                    resource_authorization.resolve_oauth_mcp_authorization(**args, admission=False),
                    observed,
                )
            with (
                patch.object(
                    resource_authorization.time, "time_ns", return_value=expiry * 1_000_000
                ),
                self.assertRaises(ValueError),
            ):
                resource_authorization.resolve_oauth_mcp_authorization(**args, admission=False)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_widened_scope_preserves_complete_quarantine_without_publication(self):
        result, vault = self._exchange_case(
            {
                "access_token": "private.widened",
                "refresh_token": "private.refresh",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "scope.not.requested.fixture",
            }
        )
        self.assertEqual(result.lifecycle.state, "action_required")
        self.assertIsNone(result.lease.operation_id)
        self.assertEqual(result.quarantines[-1]["diagnostic_code"], "scope_changed")
        self.assertEqual(result.custody[-1].state.status, "quarantined")
        self.assertEqual(len(vault.values), 2)
        self.assertIsNone(result.pointer)
        self.assertEqual(result.validations, ())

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

    def assert_recovery(self, *, replace_existing=False, after_deadline=False):
        from branespace.app.services.governance.authorizations.ceremony import (
            callback as callback_attempt,
        )
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )
        from branespace.app.services.governance.authorizations.lifecycle import reconciliation

        class SimulatedProcessExit(BaseException):
            pass

        vault = PendingVault()
        prior = source = None
        if replace_existing:
            prior, _ = self._exchange_case(
                {
                    "access_token": "private.predecessor",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
                vault=vault,
            )
            source = self.exchange_source

        def interrupt_publication(**kwargs):
            with (
                patch.object(
                    OAuthCredentialVault,
                    "read_candidate",
                    side_effect=AssertionError("live recovery opened vault"),
                ) as read,
                self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            ):
                reconciliation.reconcile_oauth_operation(
                    home=self.home,
                    plugin_source_roots=self.roots,
                    mounted_runtime=self.commands._mounted,
                    core_port=8765,
                    operation_id=kwargs["validation"].payload["operation_id"],
                )
            read.assert_not_called()
            raise SimulatedProcessExit

        with (
            patch.object(
                SQLiteAuthorizationCeremonyStore,
                "publish_candidate",
                side_effect=interrupt_publication,
            ),
            self.assertRaises(SimulatedProcessExit),
        ):
            self._exchange_case(
                {
                    "access_token": "private.recovery",
                    "refresh_token": "private.refresh",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
                vault=vault,
                source=source,
                replace_existing=replace_existing,
            )
        interrupted = self.inspect()
        self.assertEqual(interrupted.operations[-1].state.stage, "exchanging")
        self.assertEqual(len(interrupted.validations), 2 if replace_existing else 1)
        self.assertEqual(interrupted.pointer, None if prior is None else prior.pointer)
        self.assertEqual(interrupted.custody[-1].state.status, "written")
        operation_id = interrupted.operations[-1].record.payload["operation_id"]
        with (
            patch.object(
                time,
                "time_ns",
                return_value=(interrupted.operations[-1].record.payload["deadline_epoch_ms"] + 1)
                * 1_000_000,
            )
            if after_deadline
            else nullcontext(),
            patch.object(
                callback_attempt, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                reconciliation,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(vault),
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("reconciliation did DNS")),
        ):
            result = reconciliation.reconcile_oauth_operation(
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                core_port=8765,
                operation_id=operation_id,
            )
            self.assertEqual(result.lifecycle.state, "ready")
            self.assertEqual(result.validations, interrupted.validations)
            self.assertEqual(result.effects, interrupted.effects)
            self.assertEqual(len(vault.values), 2 if replace_existing else 1)
            with patch.object(
                OAuthCredentialVault,
                "read_candidate",
                side_effect=AssertionError("settled read opened vault"),
            ):
                again = reconciliation.reconcile_oauth_operation(
                    home=self.home,
                    plugin_source_roots=self.roots,
                    mounted_runtime=self.commands._mounted,
                    core_port=8765,
                    operation_id=operation_id,
                )
            self.assertEqual(again, result)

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

    def test_second_review_denial_never_creates_pending_custody(self):
        source, *_ = self.selected()
        with (
            self.presenter(),
            self.network(),
            patch.object(discovery, "review_oauth_ceremony", return_value=False),
            patch.object(discovery, "OAuthPrivateVault") as vault,
            self.assertRaises(discovery.OAuthDiscoveryDeclined),
            self.open_attempt(source) as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=True)
        current = self.inspect()
        self.assertEqual(current.lifecycle.state, "absent")
        self.assertEqual(current.approvals[-1].payload["state"], "denied")
        self.assertEqual(len(current.effects), 2)
        self.assertEqual(current.custody, ())
        vault.assert_not_called()

    def test_callback_rejects_mixup_and_replay_before_any_token_request(self):
        from urllib.parse import parse_qs, urlencode, urlsplit

        source, *_ = self.selected()
        vault, urls = PendingVault(), []
        with (
            self.presenter(),
            self.network(),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            patch.object(
                discovery, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                discovery.webbrowser, "open", side_effect=lambda url, **_: urls.append(url) or True
            ),
            self.open_attempt(source) as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=True)
            attempt.start_browser()
            params = parse_qs(urlsplit(urls[0]).query)
            callback_uri = params["redirect_uri"][0]
            fields = [
                ("iss", "https://issuer.example"),
                ("state", params["state"][0]),
                ("code", "callback-code-private"),
            ]
            before = self.inspect()
            invalid = (
                fields[1:],
                fields + [("iss", "https://issuer.example")],
                [("iss", "https://other.example"), *fields[1:]],
                fields + [("state", params["state"][0])],
                [fields[0], ("state", "Z" * 43), fields[2]],
                fields + [("code", "duplicate")],
                fields + [("error", "access_denied")],
            )
            for pairs in invalid:
                with self.assertRaises(discovery.OAuthDiscoveryUnavailable):
                    attempt.accept_callback(
                        query=urlencode(pairs).encode(), callback_uri=callback_uri
                    )
                self.assertEqual(self.inspect(), before)
            with self.assertRaises(discovery.OAuthDiscoveryUnavailable):
                attempt.accept_callback(
                    query=urlencode(fields).encode(), callback_uri=callback_uri + "/wrong"
                )
            validated = attempt.accept_callback(
                query=urlencode(fields).encode(), callback_uri=callback_uri
            )
            admitted = self.inspect()
            self.assertEqual(admitted.operations[-1].state.stage, "exchanging")
            self.assertEqual(admitted.callbacks[-1], validated.admission)
            self.assertEqual(len(self.sockets), 2)
            with self.assertRaises(discovery.OAuthDiscoveryUnavailable):
                attempt.accept_callback(query=urlencode(fields).encode(), callback_uri=callback_uri)
            validated.close()
            attempt.cancel_pending()
        self.assertEqual(self.inspect().lifecycle.state, "absent")
        self.assertEqual(vault.values, {})
        with closing(connect_existing_database(database_path(self.home))) as db:
            persisted = json.dumps(
                [to_json_compatible(e.payload) for e in SQLiteEventStore(db).list_events()]
            )
        self.assertNotIn("callback-code-private", persisted)
        self.assertNotIn(params["state"][0], persisted)
