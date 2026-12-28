"""Callback ingress resumes one selected canonical history after host runtime remount."""

import asyncio
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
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
from branespace.app.services.governance.authorizations.custody.pending import (
    OAuthPendingSecrets,
    OAuthPrivateVault,
)
from branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies import (
    AuthorizationCeremonyJournal,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from tests.integration.extensions.authorization.discovery.test_discovery_attempt import PendingVault
from tests.integration.extensions.authorization.lifecycle.test_http_callback import callback_client
from tests.integration.extensions.authorization.registration_storage.fixture import (
    missing_operation_reservation,
    storage,
)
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
        self.mounted_storage_provider = self.reopen()
        self.runtime = load_plugin_runtime_providers(
            home=self.home,
            plugin_source_roots=self.roots,
            storage_provider=self.mounted_storage_provider,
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
    def test_changed_connection_at_http_callback_entry_preserves_status(self):
        self._assert_callback_entry_refusal("connection", "http")

    def test_missing_witness_at_http_callback_entry_preserves_status(self):
        self._assert_callback_entry_refusal("witness", "http")

    def _assert_callback_entry_refusal(self, fault, ingress):
        from branespace.app.services.governance.connections import update_connection

        accept = discovery._DiscoveryAttempt.accept_callback
        removed, uncertain, refused = [], [], []

        def changed_entry(attempt, **kwargs):
            if fault == "connection":
                update_connection(
                    home=self.home,
                    plugin_source_roots=self.roots,
                    connection_id=self.connection.connection_id,
                    display_name="Changed before callback admission",
                    settings={"endpoint": "https://mcp.example/mcp"},
                    secret_refs={},
                    command_origin="local.cli",
                    storage_provider=self.reopen(),
                )
            with missing_operation_reservation(removed) if fault == "witness" else nullcontext():
                try:
                    return accept(attempt, **kwargs)
                finally:
                    uncertain.append(attempt._uncertain)

        with self.pending_callback() as (query, uri, vault):
            before, secrets = self.inspect(), dict(vault.values)
            endpoint = AppOAuthCallbackEndpoint(
                storage_provider=self.reopen(),
                app_home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                core_port=8765,
            )
            status = endpoint.inspect_authorization(connection_id=self.connection.connection_id)
            consume = endpoint.consume_callback

            def consume_known(**kwargs):
                try:
                    return consume(**kwargs)
                except Exception as error:
                    self.assertIs(type(error), discovery.OAuthDiscoveryUnavailable)
                    refused.append("unavailable")
                    raise

            with (
                patch.object(discovery._DiscoveryAttempt, "accept_callback", changed_entry),
                patch.object(vault, "read_secret", wraps=vault.read_secret) as custody_read,
            ):
                if ingress == "operation":
                    admitted = False
                    with (
                        self.assertRaises(discovery.OAuthDiscoveryUnavailable) as failure,
                        self.callback_context(query, uri),
                    ):
                        admitted = True
                    # The callback context sanitizes exceptions from its body.
                    self.assertFalse(admitted, "A refused callback yielded its validated result")
                    self.assertIs(type(failure.exception), discovery.OAuthDiscoveryUnavailable)
                else:
                    with (
                        patch.object(endpoint, "consume_callback", consume_known),
                        callback_client(endpoint) as client,
                    ):
                        response = client.get("/api/v1/oauth/callback?" + urlencode(query))
                        complete = client.get("/api/v1/oauth/complete")
                    self.assertEqual(refused, ["unavailable"])
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.text, complete.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    self.assertEqual(response.headers["referrer-policy"], "no-referrer")
                custody_read.assert_not_called()
            self.assertEqual(uncertain, [False])
            self.assertEqual(removed, ["reservation"] if fault == "witness" else [])
            self.assertEqual(
                endpoint.inspect_authorization(connection_id=self.connection.connection_id), status
            )
            self.assertEqual(self.inspect(), before)
            self.assertEqual(vault.values, secrets)
            self.assertEqual(len(self.sockets), 2)

    def test_trace_commit_unknown_cannot_release_successful_candidate_inventory(self):
        self._assert_exchange_acknowledgement_unknown("trace", TransactionCommitOutcomeUnknownError)

    def test_publication_cleanup_unknown_cannot_release_cleanup_inventory(self):
        self._assert_exchange_acknowledgement_unknown(
            "publication", TransactionRollbackOutcomeUnknownError
        )

    def _assert_exchange_acknowledgement_unknown(self, stage, failure_type):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.metadata_effects import (
            AuthorizationMetadataEffectStore,
        )

        trace, publish = (
            AuthorizationMetadataEffectStore.trace,
            AuthorizationCeremonyJournal.publish_candidate,
        )
        armed, lost = [], []
        provider = self.reopen()

        def traced(store, **kwargs):
            result = trace(store, **kwargs)
            if stage == "trace" and kwargs["expected"].record.kind == "code_exchange":
                armed.append(True)
            return result

        def published(store, **kwargs):
            result = publish(store, **kwargs)
            if stage == "publication":
                armed.append(True)
            return result

        class FaultedProvider:
            def __getattr__(inner, name):
                return getattr(provider, name)

            @contextmanager
            def phase_session(inner, **kwargs):
                with provider.phase_session(**kwargs) as owner:
                    yield owner
                if armed and not lost:
                    lost.append(True)
                    raise failure_type("synthetic acknowledged-writer reply lost")

        with self.pending_callback() as (query, uri, vault):
            with (
                patch.object(AuthorizationMetadataEffectStore, "trace", traced),
                patch.object(AuthorizationCeremonyJournal, "publish_candidate", published),
                patch.object(
                    OAuthPrivateVault, "delete_pending", wraps=OAuthPrivateVault.delete_pending
                ) as delete,
            ):
                if stage == "trace":
                    with self.callback_context(query, uri, FaultedProvider()) as (
                        attempt,
                        validated,
                    ):
                        result = exchange.exchange_authorization_code(attempt, validated)
                    self.assertEqual(result.lifecycle.state, "outcome_unknown")
                    self.assertIsNone(result.pointer)
                    self.assertEqual(
                        result.quarantines[-1]["diagnostic_code"], "exchange_outcome_unknown"
                    )
                else:
                    with (
                        self.assertRaises(discovery.OAuthDiscoveryOutcomeUnknown) as failure,
                        self.callback_context(query, uri, FaultedProvider()) as (
                            attempt,
                            validated,
                        ),
                    ):
                        exchange.exchange_authorization_code(attempt, validated)
                    self.assertIs(type(failure.exception), discovery.OAuthDiscoveryOutcomeUnknown)
                    self.assertEqual(failure.exception.operation_id, attempt.operation_id)
                    result = self.inspect()
                    self.assertIsNotNone(result.pointer)
                    self.assertEqual(result.operations[-1].state.stage, "exchanging")
                    self.assertEqual(result.lease.operation_id, attempt.operation_id)
                delete.assert_not_called()
            self.assertEqual(lost, [True])
            self.assertTrue(attempt._uncertain)
            self.assertEqual(len(result.callbacks), 1)
            pending = next(c for c in result.custody if c.record["bundle_kind"] == "pending")
            self.assertEqual(pending.state.status, "written")
            self.assertEqual(len(vault.values), 2)
            self.assertEqual(len(self.sockets), 3)
            before_replay = self.inspect()
            with (
                patch.object(OAuthPrivateVault, "read_pending") as read,
                self.assertRaises(discovery.OAuthDiscoveryUnavailable),
                self.callback_context(query, uri),
            ):
                self.fail("an uncertain consumed callback retried its token exchange")
            read.assert_not_called()
            self.assertEqual(self.inspect(), before_replay)
            self.assertEqual(len(self.sockets), 3)

    def test_callback_snapshot_cleanup_unknown_survives_vault_error_sanitization(self):
        from branespace.data_layer.common.transactions.phase import DeferredStorageSession

        with self.pending_callback() as (query, uri, vault):
            before, secrets = self.inspect(), dict(vault.values)
            with (
                patch.object(
                    DeferredStorageSession,
                    "read_oauth_source_current",
                    side_effect=TransactionRollbackOutcomeUnknownError("lost reply"),
                ),
                self.assertRaises(discovery.OAuthDiscoveryOutcomeUnknown),
                self.callback_context(query, uri),
            ):
                self.fail("uncertain callback snapshot released custody")
            self.assertEqual(self.inspect(), before)
            self.assertEqual(vault.values, secrets)
            self.assertEqual(len(self.sockets), 2)

    def test_epoch_deadline_crossing_vault_read_cannot_release_callback_data(self):
        self._assert_deadline_crosses_vault_read("epoch")

    def test_monotonic_deadline_crossing_vault_read_cannot_release_callback_data(self):
        self._assert_deadline_crosses_vault_read("monotonic")

    def _assert_deadline_crosses_vault_read(self, clock):
        epoch_now, monotonic_now = callback.time.time_ns, callback.time.monotonic
        resume = callback.resume_saved_attempt
        attempts, expired = [], []

        def resumed(**kwargs):
            attempt = resume(**kwargs)
            attempts.append(attempt)
            return attempt

        with self.pending_callback() as (query, uri, vault):
            before, secrets = self.inspect(), dict(vault.values)
            deadline = before.effects[-1].pending.payload["deadline_epoch_ms"]
            read = vault.read_secret

            def read_then_expire(ref):
                value = read(ref)
                expired.append(True)
                return value

            def epoch():
                return (deadline + 1) * 1_000_000 if expired and clock == "epoch" else epoch_now()

            def monotonic():
                if expired and clock == "monotonic":
                    return attempts[-1]._pending_monotonic_end + 1
                return monotonic_now()

            with (
                patch.object(callback, "resume_saved_attempt", resumed),
                patch.object(callback.time, "time_ns", epoch),
                patch.object(callback.time, "monotonic", monotonic),
                patch.object(vault, "read_secret", side_effect=read_then_expire) as custody_read,
                patch.object(OAuthPendingSecrets, "validate_callback") as validate,
                self.assertRaises(discovery.OAuthDiscoveryUnavailable) as failure,
                self.callback_context(query, uri),
            ):
                self.fail("callback data escaped a vault read that crossed its deadline")
            self.assertIs(type(failure.exception), discovery.OAuthDiscoveryUnavailable)
            custody_read.assert_called_once()
            validate.assert_not_called()
            self.assertEqual(expired, [True])
            self.assertEqual(len(attempts), 1)
            self.assertFalse(attempts[0]._uncertain)
            self.assertTrue(attempts[0]._closed)
            self.assertEqual(before.operations[-1].state.stage, "pending_callback")
            self.assertEqual(self.inspect(), before)
            self.assertEqual(vault.values, secrets)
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
