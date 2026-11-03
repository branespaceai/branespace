"""Callback ingress resumes one selected canonical history after host runtime remount."""

import asyncio
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from branespace.app.server.features.governance.connections.oauth import AppOAuthCallbackEndpoint
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.authorizations.ceremony import callback, discovery, exchange
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.custody.pending import OAuthPrivateVault
from branespace.data_layer.authorization_journal.ceremony.commands.ceremonies import (
    AuthorizationCeremonyJournal,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.extensions.authorization.discovery.test_discovery_attempt import PendingVault
from tests.integration.extensions.authorization.lifecycle.test_http_callback import callback_client
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_discovery_writer import (
    DiscoveryWriterContract,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)


class CallbackRecoveryFixture(SelectionFixture):
    presenter = DiscoveryWriterContract.presenter

    documents = DiscoveryWriterContract.documents

    network = DiscoveryWriterContract.network

    attempt = DiscoveryWriterContract.attempt

    select_current = DiscoveryWriterContract.select_current

    inspect = DiscoveryWriterContract.inspect

    def remount(self):
        asyncio.run(self.mounted.stop())
        self.runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=self.roots, storage_provider=self.reopen()
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=self.roots, loading_result=self.runtime
        )
        asyncio.run(self.mounted.start())

    @contextmanager
    def pending_callback(self, *, allow_refresh=False, token=None):
        self.select_current()
        vault, urls = PendingVault(), []
        token = token or dict(
            access_token="synthetic-reopened-access", token_type="Bearer", expires_in=3600
        )
        with (
            self.presenter(),
            self.network((*self.documents(), token)),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            patch.object(
                discovery, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                callback, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                exchange, "OAuthCredentialVault", side_effect=lambda: OAuthCredentialVault(vault)
            ),
            patch.object(
                discovery.webbrowser, "open", side_effect=lambda url, **_: urls.append(url) or True
            ),
        ):
            with self.attempt() as attempt:
                attempt.read("protected_resource")
                attempt.read("authorization_server")
                attempt.approve_ceremony(allow_refresh=allow_refresh)
                attempt.start_browser()
            self.assertTrue(attempt._closed)
            self.assertIsNone(attempt._owner)
            params = parse_qs(urlsplit(urls[0]).query)
            self.remount()
            yield (
                dict(
                    iss="https://issuer.example",
                    state=params["state"][0],
                    code="synthetic-reopened-code",
                ),
                params["redirect_uri"][0],
                vault,
            )

    def callback_context(self, query, uri, provider=None):
        return callback.open_oauth_callback(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            core_port=8765,
            query=urlencode(query).encode(),
            callback_uri=uri,
            storage_provider=self.reopen() if provider is None else provider,
        )


class CallbackRecoveryContract(CallbackRecoveryFixture):
    def test_http_callback_after_remount_publishes_only_once_in_selected_history(self):
        with self.pending_callback() as (query, uri, vault):
            captured = self.reopen()
            endpoint = AppOAuthCallbackEndpoint(
                storage_provider=captured,
                app_home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                core_port=8765,
            )
            with (
                callback_client(endpoint) as client,
            ):
                before = self.inspect()
                rejected = client.get(
                    "/api/v1/oauth/callback?" + urlencode(query | {"iss": "https://other.example"})
                )
                self.assertEqual(self.inspect(), before)
                accepted = client.get("/api/v1/oauth/callback?" + urlencode(query))
                completed = self.inspect()
                self.assertEqual(completed.lifecycle.state, "ready")
                self.assertIsNone(completed.lease.operation_id)
                replayed = client.get("/api/v1/oauth/callback?" + urlencode(query))
                self.assertEqual(self.inspect(), completed)
            self.assertEqual(len(self.sockets), 3)
            self.assertEqual(len(completed.callbacks), 1)
            self.assertEqual(len(vault.values), 1)
            self.assertEqual(rejected.text, accepted.text)
            self.assertEqual(accepted.text, replayed.text)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                durable = json.dumps(
                    [to_json_compatible(e.payload) for e in session.events.list_events()]
                )
            for response in (rejected, accepted, replayed):
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(response.headers["referrer-policy"], "no-referrer")
                for secret in (query["state"], query["code"], "synthetic-reopened-access"):
                    self.assertNotIn(secret, response.text + str(response.headers) + durable)

    def test_unavailable_selected_provider_preserves_pending_and_never_reads_custody(self):
        class UnavailableProvider:
            @contextmanager
            def session(inner, **kwargs):
                raise ValueError("synthetic_selected_provider_unavailable")
                yield

        with self.pending_callback() as (query, uri, vault):
            before, secrets = self.inspect(), dict(vault.values)
            with (
                patch.object(OAuthPrivateVault, "read_pending") as read,
                self.assertRaises(discovery.OAuthDiscoveryUnavailable),
                self.callback_context(query, uri, UnavailableProvider()),
            ):
                self.fail("unavailable provider resumed a callback")
            read.assert_not_called()
            self.assertEqual(self.inspect(), before)
            self.assertEqual(vault.values, secrets)
            self.assertEqual(len(self.sockets), 2)

    def test_expired_callback_preserves_pending_and_never_reads_custody(self):
        with self.pending_callback() as (query, uri, vault):
            before, secrets = self.inspect(), dict(vault.values)
            deadline = before.effects[-1].pending.payload["deadline_epoch_ms"]
            with (
                patch.object(callback.time, "time_ns", return_value=(deadline + 1) * 1_000_000),
                patch.object(OAuthPrivateVault, "read_pending") as read,
                self.assertRaises(discovery.OAuthDiscoveryUnavailable),
                self.callback_context(query, uri),
            ):
                self.fail("expired callback resumed")
            read.assert_not_called()
            self.assertEqual(self.inspect(), before)
            self.assertEqual(vault.values, secrets)
            self.assertEqual(len(self.sockets), 2)

    def test_lost_callback_commit_acknowledgement_retains_consumption_without_exchange(self):
        with self.pending_callback() as (query, uri, vault):
            lose = [False]
            provider = self.reopen()
            original = AuthorizationCeremonyJournal.admit_callback

            def admit(store, **kwargs):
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

            before_secrets = dict(vault.values)
            with (
                patch.object(AuthorizationCeremonyJournal, "admit_callback", admit),
                self.assertRaises(discovery.OAuthDiscoveryOutcomeUnknown),
                self.callback_context(query, uri, FaultedProvider()),
            ):
                self.fail("lost callback admission acknowledgement permitted an exchange")
            current = self.inspect()
            self.assertEqual(len(current.callbacks), 1)
            self.assertEqual(current.operations[-1].state.stage, "exchanging")
            self.assertIsNotNone(current.lease.operation_id)
            self.assertEqual(len(self.sockets), 2)
            self.assertEqual(vault.values, before_secrets)
            with (
                patch.object(OAuthPrivateVault, "read_pending") as read,
                self.assertRaises(discovery.OAuthDiscoveryUnavailable),
                self.callback_context(query, uri),
            ):
                self.fail("consumed callback retried an exchange")
            read.assert_not_called()
            self.assertEqual(self.inspect(), current)
            self.assertEqual(len(self.sockets), 2)

    def test_concurrent_http_callbacks_start_only_one_token_exchange(self):
        with self.pending_callback() as (query, uri, vault):
            endpoint = AppOAuthCallbackEndpoint(
                storage_provider=self.reopen(),
                app_home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                core_port=8765,
            )
            barrier = Barrier(2)

            def receive():
                with callback_client(endpoint) as client:
                    barrier.wait(timeout=10)
                    response = client.get("/api/v1/oauth/callback?" + urlencode(query))
                    return response.status_code, response.text

            with (
                ThreadPoolExecutor(max_workers=2) as pool,
            ):
                first, second = (pool.submit(receive) for _ in range(2))
                first_response, second_response = (
                    first.result(timeout=30),
                    second.result(timeout=30),
                )
                self.assertEqual(first_response, second_response)
                self.assertEqual(first_response[0], 200)
            current = self.inspect()
            self.assertEqual(current.lifecycle.state, "ready")
            self.assertIsNone(current.lease.operation_id)
            self.assertEqual(len(current.callbacks), 1)
            self.assertEqual(len(self.sockets), 3)
            self.assertEqual(len(vault.values), 1)


class SQLiteCallbackRecoveryTests(CallbackRecoveryContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCallbackRecoveryTests(CallbackRecoveryContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen


class SQLiteTypedCallbackRecoveryTests(
    CallbackRecoveryContract, TypedSelectionFixture, unittest.TestCase
):
    setUp = SelectionFixture.sqlite_setup
    arrange = TypedSelectionFixture.arrange
    reopen = storage.SQLiteConversationStorageTests.reopen
    consumer_class = "typed_capability"


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTypedCallbackRecoveryTests(
    CallbackRecoveryContract, TypedSelectionFixture, unittest.TestCase
):
    setUp = SelectionFixture.postgres_setup
    arrange = TypedSelectionFixture.arrange
    reopen = storage.PostgreSQLConversationStorageTests.reopen
    consumer_class = "typed_capability"
