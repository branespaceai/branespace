"""Selected proactive refresh keeps its canonical generation and private token custody."""

import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from threading import Event
from unittest.mock import patch
from urllib.parse import parse_qs

from branespace.app.services.governance.authorizations.ceremony import exchange
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.lifecycle import refresh
from branespace.data_layer.common.authorization_journal.ceremony.commands import completion_write
from branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies import (
    AuthorizationCeremonyJournal,
)
from branespace.data_layer.common.authorization_journal.ceremony.commands.metadata_effects import (
    AuthorizationMetadataEffectStore,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.connections.oauth._authorization.credentials import (
    POINTER_SCHEMA_ID,
    OAuthCredentialBundleMetadata,
)
from branespace.kernel.services.connections.oauth._authorization.refresh import (
    maintenance_scope,
    refresh_grant_key,
)
from branespace.kernel.services.connections.oauth._protocol.values import (
    value_digest,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_resource_custody import (
    ResourceCustodyContract,
)


class SelectedRefreshContract(CallbackRecoveryFixture):
    tool = ResourceCustodyContract.tool
    tool_receipt = ResourceCustodyContract.tool_receipt

    def test_resource_facts_warm_clock_committed_change_and_raw_graph(self):
        from tests.integration.extensions.authorization.phases.resource_retention import (
            verify_resource_retention,
        )

        verify_resource_retention(self)

    def latest_operation(self, current):
        return next(
            operation
            for operation in current.operations
            if operation.record.payload["operation_id"] == current.latest_operation_id
        )

    def latest_effect(self, current):
        return next(
            effect
            for effect in current.effects
            if effect.record.payload["operation_id"] == current.latest_operation_id
        )

    def latest_credential(self, current):
        return next(
            item
            for item in current.custody
            if item.record["operation_id"] == current.latest_operation_id
            and item.record["bundle_kind"] == "credential"
        )

    def binding_approval(self, current):
        return next(
            approval
            for approval in current.approvals
            if approval.digest == current.binding["ceremony_approval_digest"]
        )

    @contextmanager
    def initial(self, *, allow_refresh=True, expires_in=110, granted_scope=None):
        token = dict(
            access_token="synthetic-before-refresh",
            refresh_token="synthetic-refresh-token",
            token_type="Bearer",
            expires_in=expires_in,
        )
        if granted_scope is not None:
            token["scope"] = granted_scope
        with self.pending_callback(allow_refresh=allow_refresh, token=token) as (query, uri, vault):
            with self.callback_context(query, uri) as (attempt, validated):
                before = exchange.exchange_authorization_code(attempt, validated)
            # Fixture composition establishes exact pins before measured work.
            provider = self.reopen()
            with provider.session(readonly=True) as session, session.read_snapshot():
                history = session.history.current()
            self._refresh_pins = {"expected_history": history}
            if hasattr(provider, "expected_identity"):
                self._refresh_pins["expected_identity"] = history.identity
            yield before, vault

    def refresh(self, previous, vault, provider=None, *, pointer_digest=None):
        return refresh.refresh_oauth_authorization(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            connection_id=self.connection.connection_id,
            expected_pointer_digest=pointer_digest
            or value_digest(POINTER_SCHEMA_ID, previous.pointer),
            operation_deadline_epoch_ms=time.time_ns() // 1_000_000 + 60_000,
            vault=vault,
            storage_provider=(
                replace(self.reopen(), **self._refresh_pins) if provider is None else provider
            ),
        )

    def test_refresh_reopens_a_new_revision_in_the_same_binding(self):
        with (
            self.initial() as (before, vault),
            self.network(
                (
                    dict(
                        access_token="synthetic-refreshed-access",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ),
        ):
            after = self.refresh(before, vault)
            self.assertEqual(after.lifecycle.state, "ready")
            self.assertEqual(after.binding, before.binding)
            self.assertEqual(after.pointer_revision, before.pointer_revision + 1)
            self.assertGreater(after.pointer["bundle_revision"], before.pointer["bundle_revision"])
            self.assertEqual(self.latest_operation(after).state.outcome, "succeeded")
            self.assert_durable_current(after)
            self.assertEqual(len(self.sockets), 1)
            wire = self.sockets[0][1].sent
            form = parse_qs(wire[0].split(b"\r\n\r\n", 1)[1].decode())
            self.assertEqual(form["refresh_token"], ["synthetic-refresh-token"])
            self.assertEqual(form["grant_type"], ["refresh_token"])
            self.assertNotIn("code", form)
            self.assert_refresh_token(after, vault, "synthetic-refresh-token")
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                durable = json.dumps(
                    [to_json_compatible(e.payload) for e in session.events.list_events()]
                )
            for secret in ("synthetic-refreshed-access", "synthetic-refresh-token"):
                self.assertNotIn(secret, durable)

    def assert_refresh_token(self, snapshot, vault, expected):
        validation = next(
            item
            for item in snapshot.validations
            if item.digest == snapshot.pointer["validation_fact_digest"]
        )
        with closing(
            OAuthCredentialVault(vault).read_candidate(
                connection_id=self.connection.connection_id,
                metadata=OAuthCredentialBundleMetadata(validation.payload["candidate_metadata"]),
                require_current=lambda: None,
            )
        ) as material:
            self.assertEqual(material.take_refresh_token().reveal(), expected)

    def test_rotated_refresh_token_is_kept_only_in_private_custody(self):
        with (
            self.initial() as (before, vault),
            self.network(
                (
                    dict(
                        access_token="synthetic-rotated-access",
                        refresh_token="synthetic-rotated-refresh",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ),
        ):
            after = self.refresh(before, vault)
            self.assertEqual(after.lifecycle.state, "ready")
            self.assert_refresh_token(after, vault, "synthetic-rotated-refresh")
            self.assertCountEqual(
                [c.state.status for c in after.custody],
                [
                    "proven_deleted",
                    "superseded_unretired",
                    "current",
                ],
            )

    def test_fresh_credential_needs_no_refresh_or_private_read(self):
        with (
            self.initial(expires_in=3600) as (before, vault),
            self.network(()),
            patch.object(
                OAuthCredentialVault,
                "read_candidate",
                side_effect=AssertionError("unexpected custody read"),
            ) as read,
        ):
            self.assertEqual(self.refresh(before, vault), before)
            read.assert_not_called()
            self.assertEqual(self.sockets, [])

    def test_missing_refresh_consent_preserves_the_previous_generation(self):
        with self.initial(allow_refresh=False) as (before, vault), self.network(()):
            with self.assertRaises(refresh.OAuthRefreshUnavailable):
                self.refresh(before, vault)
            self.assert_durable_current(before)
            self.assertEqual(self.sockets, [])

    def test_stale_pointer_never_reserves_or_reads_credentials(self):
        with (
            self.initial() as (before, vault),
            self.network(()),
            patch.object(
                OAuthCredentialVault,
                "read_candidate",
                side_effect=AssertionError("unexpected custody read"),
            ) as read,
        ):
            with self.assertRaises(refresh.OAuthRefreshUnavailable):
                self.refresh(before, vault, pointer_digest="f" * 64)
            read.assert_not_called()
            self.assert_durable_current(before)
            self.assertEqual(self.sockets, [])

    def test_unavailable_selected_provider_cannot_reselect_or_read_credentials(self):
        opened = []

        class UnavailableProvider:
            @contextmanager
            def phase_session(inner, **kwargs):
                opened.append(True)
                raise ValueError("synthetic_selected_provider_unavailable")
                yield

            session = phase_session
            oauth_refresh_session = phase_session

            def preparation_reader(inner):
                raise ValueError("synthetic_selected_provider_unavailable")

            oauth_refresh_confirmation_reader = preparation_reader

        with (
            self.initial() as (before, vault),
            self.network(()),
            patch.object(OAuthCredentialVault, "read_candidate") as read,
        ):
            with self.assertRaises(refresh.OAuthRefreshUnavailable):
                self.refresh(before, vault, UnavailableProvider())
            self.assertEqual(opened, [True])
            read.assert_not_called()
            self.assert_durable_current(before)
            self.assertEqual(self.sockets, [])

    def test_failed_private_read_settles_known_no_effect(self):
        with (
            self.initial() as (before, vault),
            self.network(()),
            patch.object(OAuthCredentialVault, "read_candidate", side_effect=ValueError),
        ):
            after = self.refresh(before, vault)
            self.assertEqual(after.lifecycle.state, "ready")
            self.assertEqual(after.pointer, before.pointer)
            self.assertEqual(self.latest_operation(after).state.outcome, "no_effect")
            self.assertEqual(self.latest_credential(after).state.status, "proven_deleted")
            self.assertIsNone(after.lease.operation_id)
            self.assertFalse(self.latest_effect(after).state.dispatched)
            self.assertEqual(self.sockets, [])

    def _revoke_refresh_grant(self, authority):
        with self.reopen().session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session,
            ).revoke(**refresh_grant_key(authority), actor_id="local.node.operator")

    def test_revocation_after_response_preserves_unknown_rotation_without_retry(self):
        with self.initial() as (before, vault):
            authority = maintenance_scope(
                binding=before.binding, approval=self.binding_approval(before)
            )
            post = refresh.OAuthTokenHttpTransport.post_once

            def revoke(transport, **kwargs):
                response = post(transport, **kwargs)
                self._revoke_refresh_grant(authority)
                return response

            with (
                self.network(
                    (
                        dict(
                            access_token="synthetic-revoked-access",
                            refresh_token="synthetic-revoked-refresh",
                            token_type="Bearer",
                            expires_in=3600,
                        ),
                    )
                ),
                patch.object(refresh.OAuthTokenHttpTransport, "post_once", revoke),
            ):
                after = self.refresh(before, vault)
                self.assertEqual(after.lifecycle.state, "outcome_unknown")
                self.assertTrue(after.lease.unresolved)
                self.assertEqual(after.pointer, before.pointer)
                self.assertEqual(self.latest_credential(after).state.status, "quarantined")
                self.assertIsNotNone(after.quarantines[-1]["candidate_metadata"])
                with self.assertRaises(refresh.OAuthRefreshUnavailable):
                    self.refresh(before, vault)
                self.assert_durable_current(after)
                self.assertEqual(len(self.sockets), 1)

    def lose_acknowledgement(self, owner, method, *, dispatched, published=False):
        with self.initial() as (before, vault):
            armed = [False]
            provider = replace(self.reopen(), **self._refresh_pins)
            original = getattr(owner, method)

            def mark(store, **kwargs):
                result = original(store, **kwargs)
                armed[0] = True
                return result

            class FaultedProvider:
                def session(inner, **kwargs):
                    return provider.session(**kwargs)

                def preparation_reader(inner):
                    return provider.preparation_reader()

                def oauth_refresh_confirmation_reader(inner):
                    return provider.oauth_refresh_confirmation_reader()

                @contextmanager
                def oauth_refresh_session(inner, **kwargs):
                    with provider.oauth_refresh_session(**kwargs) as logical:
                        factory = logical._factory
                        logical._factory = lambda: inner.faulted_session(factory, {})
                        try:
                            yield logical
                        finally:
                            logical._factory = factory

                def phase_session(inner, **kwargs):
                    return inner.faulted_session(provider.phase_session, kwargs)

                @contextmanager
                def faulted_session(inner, factory, options):
                    with factory(**options) as phase_owner:
                        # This fixture alone reaches behind the opaque transport
                        # to fault the exact UOW commit used by the phase owner.
                        manager = phase_owner._session.transactions
                        transaction = manager.transaction

                        @contextmanager
                        def faulted(**options):
                            with transaction(**options) as scope:
                                yield scope
                            if armed[0]:
                                armed[0] = False
                                raise TransactionCommitOutcomeUnknownError(
                                    "synthetic_refresh_ack_lost"
                                )

                        manager.transaction = faulted
                        try:
                            yield phase_owner
                        finally:
                            manager.transaction = transaction

            with (
                self.network(
                    (
                        dict(
                            access_token="synthetic-ack-lost-access",
                            token_type="Bearer",
                            expires_in=3600,
                        ),
                    )
                ),
                patch.object(owner, method, mark),
            ):
                with self.assertRaises(refresh.OAuthRefreshOutcomeUnknown):
                    self.refresh(before, vault, FaultedProvider())
                after = self.inspect()
                self.assertEqual(after.lifecycle.state, "ready" if published else "refreshing")
                if published:
                    self.assertIsNone(after.lease.operation_id)
                    self.assertEqual(after.operations[-1].state.outcome, "succeeded")
                else:
                    self.assertIsNotNone(after.lease.operation_id)
                self.assertEqual(after.effects[-1].state.dispatched, dispatched)
                self.assertEqual(after.pointer == before.pointer, not published)
                with self.assertRaises(refresh.OAuthRefreshUnavailable):
                    self.refresh(before, vault)
                self.assertEqual(self.inspect(), after)
                self.assertEqual(len(self.sockets), 1 if published else 0)

    def test_lost_reservation_acknowledgement_never_dispatches_or_retries(self):
        self.lose_acknowledgement(AuthorizationCeremonyJournal, "reserve_refresh", dispatched=False)

    def test_lost_dispatch_acknowledgement_never_sends_or_retries(self):
        self.lose_acknowledgement(AuthorizationMetadataEffectStore, "dispatch", dispatched=True)

    def test_lost_publication_acknowledgement_preserves_committed_settlement_without_retry(self):
        self.lose_acknowledgement(
            completion_write, "publish_refresh_candidate", dispatched=True, published=True
        )

    def test_simultaneous_callers_share_one_exchange_and_reread_selected_state(self):
        with self.initial() as (before, vault):
            entered, release, waiting = Event(), Event(), Event()
            original = refresh.OAuthTokenHttpTransport.post_once

            def post(transport, **kwargs):
                entered.set()
                if not release.wait(10):
                    raise AssertionError("refresh fixture was not released")
                return original(transport, **kwargs)

            with (
                self.network(
                    (
                        dict(
                            access_token="synthetic-shared-access",
                            token_type="Bearer",
                            expires_in=3600,
                        ),
                    )
                ),
                patch.object(refresh.OAuthTokenHttpTransport, "post_once", post),
                ThreadPoolExecutor(max_workers=2) as pool,
            ):
                owner = pool.submit(self.refresh, before, vault)
                try:
                    self.assertTrue(entered.wait(20))
                    coordinator = self.mounted._oauth_refresh_coordinator
                    with coordinator._lock:
                        (flight,) = tuple(coordinator._owners.values())
                    original_wait = flight.wait

                    def wait(timeout):
                        waiting.set()
                        return original_wait(timeout)

                    with patch.object(flight, "wait", wait):
                        waiter = pool.submit(self.refresh, before, vault)
                        self.assertTrue(waiting.wait(5))
                        release.set()
                        first, second = owner.result(30), waiter.result(30)
                finally:
                    release.set()
            self.assertEqual(first, second)
            self.assertEqual(first.lifecycle.state, "ready")
            self.assert_durable_current(first)
            self.assertEqual(len(self.sockets), 1)
            self.assertEqual(len(first.operations), len(before.operations) + 1)
            self.assertEqual(coordinator._owners, {})

    def test_default_composition_captures_the_selected_provider_once(self):
        with (
            self.initial() as (before, vault),
            self.network(
                (
                    dict(
                        access_token="synthetic-selected-access",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ),
        ):
            after = refresh.refresh_oauth_authorization(
                storage_provider=replace(self.reopen(), **self._refresh_pins),
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                connection_id=self.connection.connection_id,
                expected_pointer_digest=value_digest(POINTER_SCHEMA_ID, before.pointer),
                operation_deadline_epoch_ms=time.time_ns() // 1_000_000 + 60_000,
                vault=vault,
            )
            self.assertEqual(after.lifecycle.state, "ready")
            self.assertEqual(after.pointer_revision, before.pointer_revision + 1)
            self.assert_durable_current(after)

    def test_recipient_rejection_after_private_read_prevents_dispatch(self):
        with self.initial() as (before, vault), self.network(()):
            current = self.tool(before.pointer["binding_digest"])
            self.tool_receipt(current)
            original = OAuthCredentialVault.read_candidate

            def reject(vault, **kwargs):
                material = original(vault, **kwargs)
                self.tool_receipt(current, rejection=True)
                return material

            with patch.object(OAuthCredentialVault, "read_candidate", reject):
                after = self.refresh(before, vault)
            self.assertEqual(after.lifecycle.state, "ready")
            self.assertEqual(after.pointer, before.pointer)
            self.assertEqual(self.latest_operation(after).state.outcome, "no_effect")
            self.assertFalse(self.latest_effect(after).state.dispatched)
            self.assertEqual(self.sockets, [])

    def test_closed_dispatch_rejects_a_substituted_effect_callback_before_network(self):
        with self.initial() as (before, vault), self.network(()):
            key = refresh_grant_key(
                maintenance_scope(
                    binding=before.binding,
                    approval=self.binding_approval(before),
                )
            )
            original = AuthorizationCeremonyJournal.metadata_effects
            revoked = []

            def effects(store, **kwargs):
                current = kwargs["require_effect_current"]

                def revoke(invocation, operation, approval, lease, scope):
                    current(invocation, operation, approval, lease, scope)
                    if not revoked:
                        ScopedPermissionGrantService(
                            grants=store._scoped_grants(),
                            events=store._events,
                            transactions=store._transactions,
                        ).revoke_in_current_transaction(
                            scope=scope,
                            **key,
                            actor_id="local.node.operator",
                        )
                        revoked.append(True)

                return original(store, **dict(kwargs, require_effect_current=revoke))

            with (
                patch.object(AuthorizationCeremonyJournal, "metadata_effects", effects),
                patch.object(
                    refresh.OAuthPublicDnsResolver,
                    "resolve",
                    side_effect=AssertionError("revoked dispatch attempted DNS"),
                ) as dns,
            ):
                # Closed dispatch must reject the substituted callback before
                # invoking it, even though the original host factory supplied it.
                # Live grant changes have separate effect-boundary coverage.
                after = self.refresh(before, vault)
                dns.assert_not_called()
            self.assertEqual(revoked, [])
            self.assertEqual(after.lifecycle.state, "ready")
            self.assertEqual(after.pointer, before.pointer)
            self.assertEqual(self.latest_operation(after).state.outcome, "no_effect")
            self.assertFalse(self.latest_effect(after).state.dispatched)
            self.assertEqual(self.sockets, [])
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                grant, _ = session.scoped_permissions.get_current_with_event_revision(**key)
                self.assertEqual(grant.status.value, "active")


class SQLiteSelectedRefreshTests(SelectedRefreshContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedRefreshTests(SelectedRefreshContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
