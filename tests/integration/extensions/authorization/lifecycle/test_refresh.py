"""Actual fixed refresh provider, bounded HTTP transport and durable publication."""

import json
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs

from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.lifecycle import refresh as refresh_attempt
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    POINTER_SCHEMA_ID,
    OAuthCredentialBundleMetadata,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    maintenance_scope,
    refresh_grant_key,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from tests.integration.extensions.authorization.discovery import test_discovery_attempt as fixture
from tests.support.substrate.home import sqlite_storage_provider


class OAuthRefreshTests(fixture.OAuthDiscoveryScenario, unittest.TestCase):
    def test_recovery_proves_an_interrupted_refresh_was_not_dispatched_and_restores_its_pointer(
        self,
    ):
        from branespace.app.services.governance.authorizations.lifecycle import reconciliation

        class SimulatedProcessExit(BaseException):
            pass

        previous, vault = self.initial()
        with (
            patch.object(OAuthCredentialVault, "read_candidate", side_effect=SimulatedProcessExit),
            self.assertRaises(SimulatedProcessExit),
        ):
            self.refresh(previous, vault)
        interrupted = self.inspect()
        self.assertEqual(interrupted.lifecycle.state, "refreshing")
        self.assertFalse(interrupted.effects[-1].state.dispatched)
        with (
            patch.object(
                reconciliation,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(vault),
            ),
            patch(
                "socket.getaddrinfo",
                side_effect=AssertionError("local refresh closure used network"),
            ),
        ):
            result = reconciliation.reconcile_oauth_operation(
                storage_provider=self._refresh_provider,
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                core_port=8765,
                operation_id=interrupted.operations[-1].record.payload["operation_id"],
            )
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.operations[-1].state.outcome, "no_effect")
        self.assertEqual(result.custody[-1].state.status, "proven_deleted")
        self.assertEqual(len(vault.values), 1)

    def test_recovery_publishes_only_the_saved_refresh_candidate_after_the_dispatch_deadline(self):
        from branespace.app.services.governance.authorizations.lifecycle import reconciliation
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
            PublishRefreshCandidate,
        )

        class SimulatedProcessExit(BaseException):
            pass

        previous, vault = self.initial()
        transition = refresh_attempt._RefreshAttempt._transition

        def interrupt_publication(attempt, command):
            if type(command) is PublishRefreshCandidate:
                raise SimulatedProcessExit
            return transition(attempt, command)

        with (
            self.network(
                (
                    {
                        "access_token": "recovered.refresh.access.fixture",
                        "refresh_token": "recovered.rotation.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            patch.object(
                refresh_attempt._RefreshAttempt,
                "_transition",
                interrupt_publication,
            ),
            self.assertRaises(SimulatedProcessExit),
        ):
            self.refresh(previous, vault)
        interrupted = self.inspect()
        self.assertEqual(interrupted.lifecycle.state, "refreshing")
        self.assertEqual(interrupted.pointer, previous.pointer)
        self.assertEqual(interrupted.custody[-1].state.status, "written")
        self.assertEqual(len(interrupted.validations), len(previous.validations) + 1)
        operation = interrupted.operations[-1]
        with (
            patch.object(
                time,
                "time_ns",
                return_value=(operation.record.payload["deadline_epoch_ms"] + 1) * 1_000_000,
            ),
            patch.object(
                reconciliation,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(vault),
            ),
            patch(
                "socket.getaddrinfo",
                side_effect=AssertionError("refresh recovery contacted network"),
            ),
        ):
            result = reconciliation.reconcile_oauth_operation(
                storage_provider=self._refresh_provider,
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                core_port=8765,
                operation_id=operation.record.payload["operation_id"],
            )
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(result.binding, previous.binding)
        self.assertEqual(result.pointer["bundle_revision"], previous.pointer["bundle_revision"] + 1)
        audited = self.inspect()
        self.assertEqual(audited.validations, interrupted.validations)
        self.assertEqual(audited.effects, interrupted.effects)
        self.assert_durable_current(result, history=audited)
        self.assertEqual(len(self.sockets), 1)

    def test_known_cancellation_uses_committed_time_to_avoid_reviving_an_expired_credential(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.refresh import (
            refresh_no_effect_target,
        )

        validation = SimpleNamespace(
            digest="candidate",
            payload={
                "candidate_metadata": {
                    "expires_at_epoch_ms": 1000,
                }
            },
        )
        pointer = {"validation_fact_digest": "candidate"}
        self.assertEqual(
            refresh_no_effect_target(pointer, (validation,), "1970-01-01T00:00:00.999Z"), "ready"
        )
        for timestamp in ("1970-01-01T00:00:01.000Z", "1970-01-01T00:00:02.000Z"):
            self.assertEqual(
                refresh_no_effect_target(pointer, (validation,), timestamp), "action_required"
            )

    def test_revocation_after_dispatch_retains_the_rotated_candidate_without_publication(self):
        previous, vault = self.initial()
        authority = maintenance_scope(binding=previous.binding, approval=previous.approvals[-1])
        post = refresh_attempt.OAuthTokenHttpTransport.post_once

        def revoke_after_response(transport, **kwargs):
            response = post(transport, **kwargs)
            with closing(connect_existing_database(database_path(self.home))) as db:
                ScopedPermissionGrantService(
                    grants=SQLiteScopedPermissionGrantStore(db),
                    events=SQLiteEventStore(db),
                    transactions=SQLiteUnitOfWork(db),
                ).revoke(**refresh_grant_key(authority), actor_id="local.node.operator")
            return response

        with (
            self.network(
                (
                    {
                        "access_token": "revoked.rotation.fixture",
                        "refresh_token": "revoked.new.refresh.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            patch.object(
                refresh_attempt.OAuthTokenHttpTransport, "post_once", revoke_after_response
            ),
        ):
            result = self.refresh(previous, vault)
        self.assertEqual(result.lifecycle.state, "outcome_unknown")
        self.assertTrue(result.lease.unresolved)
        self.assertEqual(result.pointer, previous.pointer)
        self.assertIsNotNone(result.quarantines[-1]["candidate_metadata"])
        self.assertEqual(result.custody[-1].state.status, "quarantined")
        self.assertEqual(len(vault.values), 2)
        self.assertEqual(len(self.sockets), 1)

    def test_simultaneous_callers_share_one_request_and_waiters_reread_the_new_pointer(self):
        previous, vault = self.initial()
        entered, release, waiting = Event(), Event(), Event()
        original = refresh_attempt.OAuthTokenHttpTransport.post_once

        def post(transport, **kwargs):
            entered.set()
            if not release.wait(5):
                raise AssertionError("refresh fixture was not released")
            return original(transport, **kwargs)

        with (
            self.network(
                (
                    {
                        "access_token": "shared.rotation.fixture",
                        "refresh_token": "rotated.refresh.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            patch.object(refresh_attempt.OAuthTokenHttpTransport, "post_once", post),
            patch.object(
                refresh_attempt,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(vault),
            ),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            owner = pool.submit(self.refresh, previous, vault)
            self.assertTrue(entered.wait(15))
            coordinator = self.commands._mounted._oauth_refresh_coordinator
            with coordinator._lock:
                (flight,) = tuple(coordinator._owners.values())
            original_wait = flight.wait

            def wait(timeout):
                waiting.set()
                return original_wait(timeout)

            with patch.object(flight, "wait", wait):
                waiter = pool.submit(self.refresh, previous, vault)
                self.assertTrue(waiting.wait(5))
                release.set()
                first, second = owner.result(25), waiter.result(25)
        self.assertEqual(first, second)
        self.assertEqual(first.lifecycle.state, "ready")
        self.assertEqual(len(self.sockets), 1)
        self.assertEqual(len(first.operations), len(previous.operations) + 1)
        self.assertEqual(coordinator._owners, {})

    def test_refresh_scope_reduction_quarantines_complete_material_and_requires_action(self):
        previous, vault = self.initial()
        with self.network(
            (
                {
                    "access_token": "reduced.scope.fixture",
                    "refresh_token": "reduced.refresh.fixture",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "scope": "",
                },
            )
        ):
            result = self.refresh(previous, vault)
        self.assertEqual(result.lifecycle.state, "action_required")
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.binding, previous.binding)
        self.assertEqual(result.quarantines[-1]["diagnostic_code"], "scope_changed")
        self.assertEqual(result.custody[-1].state.status, "quarantined")
        self.assertEqual(len(vault.values), 2)

    def test_failure_before_dispatch_proves_candidate_absence_and_restores_ready(self):
        previous, vault = self.initial()
        with (
            patch.object(OAuthCredentialVault, "read_candidate", side_effect=ValueError),
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("failed vault read did DNS")
            ) as dns,
        ):
            result = self.refresh(previous, vault)
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.operations[-1].state.outcome, "no_effect")
        self.assertIsNone(result.lease.operation_id)
        self.assertEqual(result.custody[-1].state.status, "proven_deleted")
        self.assertEqual(result.effects[-1].trace["dispatch_classification"], "not_dispatched")
        dns.assert_not_called()

    def initial(self, *, consent=True):
        result = self._exchange_case(
            {
                "access_token": "old.access.refresh.fixture",
                "refresh_token": "old.refresh.fixture",
                "token_type": "Bearer",
                "expires_in": 110,
            },
            allow_refresh=consent,
        )
        # Capture the initialized fixture's admission before the measured refresh;
        # the deferred phase must never discover its own expected identity.
        provider = sqlite_storage_provider(self.home)
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self._refresh_provider = replace(
            provider, expected_identity=history.identity, expected_history=history
        )
        return result

    def refresh(self, previous, vault):
        with patch.object(
            refresh_attempt, "OAuthCredentialVault", side_effect=lambda: OAuthCredentialVault(vault)
        ):
            return refresh_attempt.refresh_oauth_authorization(
                storage_provider=self._refresh_provider,
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                connection_id=previous.binding["connection_id"],
                expected_pointer_digest=value_digest(POINTER_SCHEMA_ID, previous.pointer),
                operation_deadline_epoch_ms=time.time_ns() // 1_000_000 + 60000,
            )

    def test_refresh_publishes_a_new_revision_with_the_same_binding_and_inherits_only_its_own_refresh_token(
        self,
    ):
        previous, vault = self.initial()
        authority = maintenance_scope(binding=previous.binding, approval=previous.approvals[-1])
        with closing(connect_existing_database(database_path(self.home))) as db:
            _, grant_revision = SQLiteScopedPermissionGrantStore(
                db
            ).get_current_with_event_revision(**refresh_grant_key(authority))
        with self.network(
            (
                {
                    "access_token": "new.access.refresh.fixture",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )
        ):
            result = self.refresh(previous, vault)
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(result.operations[-1].state.outcome, "succeeded")
        self.assertEqual(result.binding, previous.binding)
        self.assertEqual(result.binding_revision, previous.binding_revision)
        self.assertEqual(result.pointer_revision, previous.pointer_revision + 1)
        self.assertEqual(result.pointer["bundle_revision"], 2)
        self.assertEqual(
            [c.state.status for c in result.custody],
            ["proven_deleted", "superseded_unretired", "current"],
        )
        self.assertEqual(result.effects[-1].record.payload["grant_event_revision"], grant_revision)
        self.assertNotIn("initiator", result.effects[-1].trace)
        self.assertEqual(
            result.effects[-1].trace["caller_plugin_id"], "ai.branespace.core.connections"
        )
        self.assertEqual(len(self.sockets), 1)
        wire = self.sockets[0][1].sent
        self.assertEqual(len(wire), 1)
        form = parse_qs(wire[0].split(b"\r\n\r\n", 1)[1].decode())
        self.assertEqual(form["grant_type"], ["refresh_token"])
        self.assertEqual(form["refresh_token"], ["old.refresh.fixture"])
        self.assertNotIn("code", form)
        material = OAuthCredentialVault(vault).read_candidate(
            connection_id=result.binding["connection_id"],
            metadata=OAuthCredentialBundleMetadata(
                result.validations[-1].payload["candidate_metadata"]
            ),
            require_current=lambda: None,
        )
        self.assertEqual(material.take_refresh_token().reveal(), "old.refresh.fixture")
        with closing(connect_existing_database(database_path(self.home))) as db:
            _, revision = SQLiteScopedPermissionGrantStore(db).get_current_with_event_revision(
                **refresh_grant_key(authority)
            )
            self.assertEqual(revision, grant_revision)
            rendered = json.dumps(
                [dict(e.payload) for e in SQLiteEventStore(db).list_events()], default=str
            )
            for secret in ("old.refresh.fixture", "new.access.refresh.fixture"):
                self.assertNotIn(secret, rendered)
        self.assert_durable_current(result)

    def test_dispatched_invalid_response_retains_the_old_pointer_and_unknown_owner_without_retry(
        self,
    ):
        previous, vault = self.initial()
        with self.network(({"access_token": "incomplete.rotation.fixture"},)):
            result = self.refresh(previous, vault)
        self.assertEqual(result.lifecycle.state, "outcome_unknown")
        self.assertEqual(result.pointer, previous.pointer)
        self.assertTrue(result.lease.unresolved)
        self.assertEqual(result.quarantines[-1]["diagnostic_code"], "refresh_outcome_unknown")
        self.assertEqual(len(self.sockets), 1)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("retry did DNS")),
            self.assertRaises(refresh_attempt.OAuthRefreshUnavailable),
        ):
            self.refresh(previous, vault)

    def test_revoked_maintenance_grant_denies_before_any_vault_read_or_dns(self):
        from branespace.app.services.governance.authorizations.lifecycle.commands import (
            inspect_oauth_authorization,
        )

        previous, vault = self.initial()
        query = dict(
            storage_provider=self._refresh_provider,
            home=self.home,
            connection_id=previous.binding["connection_id"],
        )
        self.assertTrue(inspect_oauth_authorization(**query)["refresh_available"])
        authority = maintenance_scope(binding=previous.binding, approval=previous.approvals[-1])
        with closing(connect_existing_database(database_path(self.home))) as db:
            ScopedPermissionGrantService(
                grants=SQLiteScopedPermissionGrantStore(db),
                events=SQLiteEventStore(db),
                transactions=SQLiteUnitOfWork(db),
            ).revoke(**refresh_grant_key(authority), actor_id="local.node.operator")
        self.assertFalse(inspect_oauth_authorization(**query)["refresh_available"])
        with (
            patch.object(
                OAuthCredentialVault,
                "read_candidate",
                side_effect=AssertionError("denied refresh read vault"),
            ) as read,
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("denied refresh did DNS")
            ) as dns,
            self.assertRaises(refresh_attempt.OAuthRefreshUnavailable),
        ):
            self.refresh(previous, vault)
        read.assert_not_called()
        dns.assert_not_called()
        self.assert_durable_current(previous)

    def test_refresh_token_without_operator_consent_is_not_shown_as_usable_refresh(self):
        from branespace.app.services.governance.authorizations.lifecycle.commands import (
            inspect_oauth_authorization,
        )

        previous, _ = self.initial(consent=False)
        with patch("socket.getaddrinfo", side_effect=AssertionError("Status inspection used DNS")):
            status = inspect_oauth_authorization(
                storage_provider=self._refresh_provider,
                home=self.home,
                connection_id=previous.binding["connection_id"],
            )
        self.assertEqual(status["lifecycle_state"], "ready")
        self.assertFalse(status["refresh_available"])
