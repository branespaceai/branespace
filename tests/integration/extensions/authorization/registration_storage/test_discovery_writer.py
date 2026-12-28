"""Real mounted discovery uses the captured adapter through consent, effects and cleanup."""

import json
import os
import unittest
from unittest.mock import patch

from branespace.app.runtime.oauth.metadata_http import OAuthPublicDnsResolver
from branespace.app.services.governance.authorizations.ceremony import discovery
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
)
from tests.integration.extensions.authorization.discovery.test_discovery_attempt import (
    OAuthDiscoveryScenario,
)
from tests.integration.extensions.authorization.registration_storage.fixture import (
    storage,
)
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    DiscoverySelectionFixture,
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)


class DiscoveryWriterContract(DiscoverySelectionFixture):
    presenter = OAuthDiscoveryScenario.presenter
    documents = OAuthDiscoveryScenario.documents
    network = OAuthDiscoveryScenario.network

    def test_two_acknowledged_reads_and_cleanup_survive_independent_reopen(self):
        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            first = attempt.read("protected_resource")
            self.assertEqual(len(first.payload["public_document"]["authorization_servers"]), 2)
            second = attempt.read("authorization_server")
            self.assertEqual(second.payload["public_document"]["issuer"], "https://issuer.example")
            self.assertEqual(len(self.inspect().effects), 2)
        current = self.inspect()
        self.assertEqual(current.lifecycle.state, "absent")
        self.assertIsNone(current.lease.operation_id)
        self.assertEqual(
            [e.trace["terminal_state"] for e in current.effects], ["succeeded", "succeeded"]
        )
        self.assertEqual(len(self.sockets), 2)
        for _, socket in self.sockets:
            self.assertEqual(len(socket.sent), 1)
            self.assertNotIn(b"Authorization:", socket.sent[0])
            self.assertTrue(socket.closed)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            persisted = json.dumps(
                [to_json_compatible(e.payload) for e in session.events.list_events()]
            )
        self.assertNotIn("private-raw-marker", persisted)

    def test_browser_callback_and_exchange_publish_one_reopenable_binding(self):
        self.complete_initial_sign_in(allow_refresh=False)

    def complete_initial_sign_in(self, *, allow_refresh):
        from urllib.parse import parse_qs, urlencode, urlsplit

        from branespace.app.services.governance.authorizations.ceremony import exchange
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )
        from branespace.app.services.governance.authorizations.custody.pending import (
            OAuthPrivateVault,
        )
        from tests.integration.extensions.authorization.discovery.test_discovery_attempt import (
            PendingVault,
        )

        self.select_current()
        vault, urls = PendingVault(), []
        token = dict(
            access_token="synthetic-selected-access",
            token_type="Bearer",
            expires_in=3600,
            scope="read",
        )
        if allow_refresh:
            token["refresh_token"] = "synthetic-selected-refresh"
        with (
            self.presenter(),
            self.network((*self.documents(), token)),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            patch.object(
                discovery, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                exchange, "OAuthCredentialVault", side_effect=lambda: OAuthCredentialVault(vault)
            ),
            patch.object(
                discovery.webbrowser, "open", side_effect=lambda url, **_: urls.append(url) or True
            ),
            self.attempt() as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=allow_refresh)
            attempt.start_browser()
            params = parse_qs(urlsplit(urls[0]).query)
            validated = attempt.accept_callback(
                query=urlencode(
                    dict(
                        iss="https://issuer.example",
                        state=params["state"][0],
                        code="synthetic-code",
                    )
                ).encode(),
                callback_uri=params["redirect_uri"][0],
            )
            completed = exchange.exchange_authorization_code(attempt, validated)
        self.assert_durable_current(completed)
        self.assertEqual(completed.lifecycle.state, "ready")
        self.assertIsNone(completed.lease.operation_id)
        self.assertIsNotNone(completed.pointer)
        self.assertEqual(len(self.sockets), 3)
        self.assertTrue(
            all(
                c.state.status == "proven_deleted"
                for c in completed.custody
                if c.record["bundle_kind"] == "pending"
            )
        )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            from branespace.kernel.services.connections.oauth._authorization.refresh import (
                maintenance_scope,
                refresh_grant_key,
            )

            if allow_refresh:
                approval = next(
                    item
                    for item in completed.approvals
                    if item.digest == completed.binding["ceremony_approval_digest"]
                )
                grant = session.scoped_permissions.get(
                    **refresh_grant_key(
                        maintenance_scope(binding=completed.binding, approval=approval)
                    )
                )
                self.assertIsNotNone(grant)
            persisted = json.dumps(
                [to_json_compatible(e.payload) for e in session.events.list_events()]
            )
        for secret in (
            "synthetic-selected-access",
            "synthetic-selected-refresh",
            "synthetic-code",
            "private-raw-marker",
        ):
            self.assertNotIn(secret, persisted)

    def test_denial_has_no_network_effect_and_reopens_as_denied(self):
        self.select_current()
        with (
            self.presenter(accept=False),
            patch.object(
                OAuthPublicDnsResolver, "resolve", side_effect=AssertionError("denial did DNS")
            ) as dns,
            self.assertRaises(discovery.OAuthDiscoveryDeclined),
            self.attempt(),
        ):
            self.fail("denied discovery started")
        dns.assert_not_called()
        current = self.inspect()
        self.assertEqual(current.approvals[-1].payload["state"], "denied")
        self.assertFalse(current.effects)
        self.assertIsNone(current.lease.operation_id)

    def test_fixed_source_read_composes_ceremony_and_source_evidence(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
            ProjectionAccess,
        )

        read, observed = ProjectionAccess.read, []

        def capture(access, *args, **kwargs):
            rows = read(access, *args, **kwargs)
            roles = {row.get("record_role") for row in rows}
            if any(isinstance(role, str) and role.startswith("input_") for role in roles):
                observed.append((access.dialect, roles))
            return rows

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            attempt.read("protected_resource")
            with patch.object(ProjectionAccess, "read", capture):
                attempt._check_current()
            self.assertEqual(len(observed), 1)
            dialect, roles = observed[0]
            # Native plans stay separate where composition regresses execution.
            # SQLite/PostgreSQL acquire the ceremony in this same statement.
            combined = dialect in ("sqlite", "postgresql")
            self.assertEqual("p0" in roles, combined)
            if combined:
                self.assertIn("event", roles)
                self.assertIn("p1", roles)
            self.assertEqual(len(self.sockets), 1)

    def test_unconfirmed_source_snapshot_cleanup_preserves_uncertain_attempt(self):
        from branespace.data_layer.common.transactions.phase import DeferredStorageSession

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            attempt.read("protected_resource")
            with (
                patch.object(
                    DeferredStorageSession,
                    "read_oauth_source_current",
                    side_effect=TransactionRollbackOutcomeUnknownError("synthetic lost reply"),
                ),
                self.assertRaises(discovery.OAuthDiscoveryOutcomeUnknown),
            ):
                attempt._check_current()
            self.assertTrue(attempt._uncertain)
            with self.assertRaises(discovery.OAuthDiscoveryUnavailable):
                attempt._check_current()
            self.assertEqual(len(self.sockets), 1)
        self.assertEqual(self.inspect().lease.operation_id, attempt.operation_id)

    def test_duplicate_effect_identity_blocks_the_next_request_after_reopen(self):
        from branespace.kernel.services.connections.oauth._journals.effect_events import (
            EFFECT_RESERVED_EVENT,
        )

        self.select_current()
        with (
            self.presenter(),
            self.network(),
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            self.attempt() as attempt,
        ):
            attempt.read("protected_resource")
            with self.provider.session() as session, session.transaction():
                event = session.events.list_events_by_type(event_types=(EFFECT_RESERVED_EVENT,))[0]
                session.events.append(
                    event_type=event.event_type,
                    source=event.source,
                    actor_id=event.actor_id,
                    payload=event.payload,
                )
            attempt.read("authorization_server")
        self.assertEqual(len(self.sockets), 1)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.inspect()


class SQLiteDiscoveryWriterTests(DiscoveryWriterContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLDiscoveryWriterTests(DiscoveryWriterContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen


class SQLiteTypedDiscoveryWriterTests(
    DiscoveryWriterContract, TypedSelectionFixture, unittest.TestCase
):
    setUp = SelectionFixture.sqlite_setup
    arrange = TypedSelectionFixture.arrange
    reopen = storage.SQLiteConversationStorageTests.reopen
    consumer_class = "typed_capability"


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTypedDiscoveryWriterTests(
    DiscoveryWriterContract, TypedSelectionFixture, unittest.TestCase
):
    setUp = SelectionFixture.postgres_setup
    arrange = TypedSelectionFixture.arrange
    reopen = storage.PostgreSQLConversationStorageTests.reopen
    consumer_class = "typed_capability"
