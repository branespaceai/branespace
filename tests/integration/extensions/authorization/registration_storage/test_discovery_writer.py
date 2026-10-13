"""Real mounted discovery uses the captured adapter through consent, effects and cleanup."""

import json
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.governance.authorizations.ceremony import discovery
from branespace.data_layer.authorization_journal.metadata_effects import (
    AuthorizationMetadataEffectStore,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.extensions.authorization.discovery.test_discovery_attempt import (
    OAuthDiscoveryScenario,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)


class DiscoveryWriterContract(SelectionFixture):
    presenter = OAuthDiscoveryScenario.presenter
    documents = OAuthDiscoveryScenario.documents
    network = OAuthDiscoveryScenario.network

    def attempt(self, provider=None):
        return discovery.open_oauth_metadata_discovery(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            core_port=8765,
            source_id=self.source_id,
            expected_source_revision=None,
            connection_id=self.connection.connection_id,
            consumer_class=getattr(self, "consumer_class", "remote_mcp"),
            storage_provider=self.provider if provider is None else provider,
        )

    def select_current(self):
        return self.select(
            query=self.query | {"consumer_class": getattr(self, "consumer_class", "remote_mcp")}
        )

    def inspect(self):
        def denied(*_):
            self.fail("readback attempted admission")

        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            store = session.authorization_ceremony_store(
                require_parents_current=denied,
                require_presenter_decision=denied,
                require_coordinator_start=denied,
            )
            return store.get_for_connection(
                self.connection.connection_id,
                "connection.authorization.oauth.authorization_code_pkce.v1",
            )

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
            attempt.approve_ceremony(allow_refresh=False)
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
        self.assertEqual(self.inspect(), completed)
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
            persisted = json.dumps(
                [to_json_compatible(e.payload) for e in session.events.list_events()]
            )
        for secret in ("synthetic-selected-access", "synthetic-code", "private-raw-marker"):
            self.assertNotIn(secret, persisted)

    def test_denial_has_no_network_effect_and_reopens_as_denied(self):
        self.select_current()
        with (
            self.presenter(accept=False),
            patch("socket.getaddrinfo", side_effect=AssertionError("denial did DNS")),
            self.assertRaises(discovery.OAuthDiscoveryDeclined),
            self.attempt(),
        ):
            self.fail("denied discovery started")
        current = self.inspect()
        self.assertEqual(current.approvals[-1].payload["state"], "denied")
        self.assertFalse(current.effects)
        self.assertIsNone(current.lease.operation_id)

    def test_lost_dispatch_acknowledgement_is_inspectable_and_never_retried(self):
        self.select_current()
        provider = self.provider
        lose = [False]
        original = AuthorizationMetadataEffectStore.dispatch

        def dispatch(store, **kwargs):
            result = original(store, **kwargs)
            lose[0] = True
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
                        if lose[0]:
                            lose[0] = False
                            raise TransactionCommitOutcomeUnknownError("synthetic_ack_lost")

                    session.transaction = faulted
                    yield session

        with (
            self.presenter(),
            self.network(),
            patch.object(AuthorizationMetadataEffectStore, "dispatch", dispatch),
            self.assertRaises(discovery.OAuthDiscoveryOutcomeUnknown),
            self.attempt(FaultedProvider()) as attempt,
        ):
            attempt.read("protected_resource")
        current = self.inspect()
        self.assertEqual(current.effects[0].state.stage, "dispatched")
        self.assertEqual(current.lifecycle.state, "authorizing")
        self.assertFalse(self.sockets)
        with (
            self.presenter(),
            patch("socket.getaddrinfo", side_effect=AssertionError("uncertain effect replayed")),
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            self.attempt(),
        ):
            self.fail("unresolved writer was stolen")
        self.assertEqual(self.inspect(), current)

    def test_duplicate_effect_identity_blocks_the_next_request_after_reopen(self):
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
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
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.inspect()

    def test_unavailable_selected_provider_never_starts_a_ceremony(self):
        self.select_current()

        class Unavailable:
            @contextmanager
            def session(inner, **kwargs):
                raise ValueError("selected provider unavailable")
                yield

        with (
            self.presenter(),
            patch("socket.getaddrinfo", side_effect=AssertionError("no storage did DNS")),
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            self.attempt(Unavailable()),
        ):
            self.fail("missing provider started")
        self.assertIsNone(self.inspect())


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
