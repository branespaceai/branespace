"""Actual staged catalog gateway, selected journal and one-use network custody."""

import os
import socket
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.governance.connections.remote_tools import AppRemoteToolEndpoint
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryOutcomeUnknown,
    RemoteCatalogDiscoveryUnavailable,
    RemoteCatalogReadinessExpired,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    static_mcp_recipient_acceptance_id,
)
from tests.integration.extensions.catalogs import test_selected_catalog_grants as grants
from tests.integration.extensions.catalogs.test_selected_client_selections import (
    _NativeClientSelectionReads,
)
from tests.integration.extensions.mcp_gateway.commands import test_http_client_selection as http
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.support.extensions.mcp_gateway import (
    fault_server,
    lose_catalog_writer_acknowledgement,
    reply,
    tool,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault

TOKEN = "synthetic-selected-catalog-bearer"


class SelectedCatalogDiscoveryContract:
    initialize = grants.SelectedCatalogGrantContract.initialize
    events = grants.SelectedCatalogGrantContract.events
    new_catalog = grants.SelectedCatalogGrantContract.new_catalog
    new_authority = grants.SelectedCatalogGrantContract.new_authority
    command = grants.SelectedCatalogGrantContract.command
    proof = grants.SelectedCatalogGrantContract.proof

    @contextmanager
    def no_catalog_network(self):
        # Losing a receipt reader can retire its transport. Permit an independent
        # connection to the exact local fixture while still prohibiting MCP DNS
        # and direct transport, including a replay whose error was swallowed.
        native = socket.getaddrinfo
        unexpected = []

        def resolve(host, port, *args, **kwargs):
            if (host, port) == getattr(self, "database_endpoint", None):
                return native(host, port, *args, **kwargs)
            unexpected.append((host, port))
            raise AssertionError("Catalog operation performed outbound resolution")

        with (
            patch.object(socket, "getaddrinfo", resolve),
            patch.object(
                self.http,
                "_open_connection",
                side_effect=AssertionError("Catalog operation opened MCP transport"),
            ) as connect,
        ):
            yield
        self.assertEqual(unexpected, [])
        connect.assert_not_called()

    def prepare(self, *, static=False):
        grants.SelectedCatalogGrantContract.prepare(self, static=static)
        review = self.authority.inspect_saved(**self.query)
        self.command(review, **({"presenter_proof": self.proof(review)} if static else {}))
        self.review = self.authority.inspect_saved(**self.query)
        handler = next(
            h.handler
            for h in self.runtime.provider_handlers
            if h.capability_name == "mcp.catalog.read"
        )
        self.gateway = handler.__wrapped__.__globals__
        self.http = self.gateway["http"]
        self.discovery = RemoteCatalogDiscovery(authority=self.authority)
        if static:
            self.vault = RecordingReadWriteVault()
            self.reference = SecretRef.parse("env:SYNTHETIC_MCP_NEVER_READ")
            self.vault.store_secret(self.reference, SecretValue(TOKEN))
            self.discovery._vault = self.vault
        self.addCleanup(self.discovery.close)
        self.body = dict(
            self.query,
            authority_requirement_id=self.review.authority_requirement_id,
            expected_selection_revision=self.review.selection_revision,
            expected_grant_revision=self.review.grant_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )

    def test_actual_gateway_commits_before_bytes_and_duplicate_reopen_never_rediscovers(self):
        self.prepare()
        states = []

        def behavior(body, _headers):
            identity = self.discovery._live._record.payload["operation_id"]
            states.append(self.discovery.inspect_operation(operation_id=identity).status)
            return reply(body, {"tools": [tool("synthetic")]})

        before = self.events()
        with fault_server(self.http, behavior) as seen:
            result = self.discovery.discover_command(**self.body)
        self.assertEqual((result.status, result.dispatch_status), ("observed", "started"), result)
        self.assertEqual(states, ["dispatch_started"])
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.events()), len(before) + 3)
        self.assertEqual(self.discovery.observation(operation_id=result.operation_id), result)
        fresh = RemoteCatalogDiscovery(authority=self.authority)
        self.addCleanup(fresh.close)
        with self.no_catalog_network():
            repeated = fresh.discover_command(**self.body)
            latest = fresh.inspect_latest(**self.query)
        self.assertTrue(repeated.duplicate)
        self.assertEqual(repeated.operation_id, result.operation_id)
        self.assertIsNone(repeated.response)
        self.assertEqual(latest.operation_id, result.operation_id)

    def test_static_catalog_closes_storage_before_one_vault_read_and_two_pages(self):
        self.prepare(static=True)
        provider, active = self.discovery._provider, []

        class ObservedSessions:
            @contextmanager
            def phase_session(self, **values):
                with provider.phase_session(**values) as owner:
                    active.append(owner)
                    try:
                        yield owner
                    finally:
                        active.remove(owner)

            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    active.append(storage)
                    try:
                        yield storage
                    finally:
                        active.remove(storage)

        self.discovery._provider = ObservedSessions()
        read = self.vault.read_secret

        def checked_read(reference):
            self.assertFalse(active)
            context = self.discovery._live
            self.assertTrue(context._acknowledged)
            self.assertEqual(
                self.discovery._read(context._record.payload["operation_id"]).state,
                "dispatch_started",
            )
            return read(reference)

        def behavior(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
            return (
                reply(body, {"tools": [tool("second")]})
                if "cursor" in body["params"]
                else reply(body, {"tools": [tool("first")], "nextCursor": "next"})
            )

        with (
            patch.object(self.vault, "read_secret", checked_read),
            fault_server(self.http, behavior) as seen,
        ):
            result = self.discovery.discover_command(**self.body)
        self.assertEqual((result.status, result.dispatch_status), ("observed", "started"), result)
        self.assertEqual(result.response.payload["tool_count"], 2)
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.vault.read_refs, [str(self.reference)])
        self.assertNotIn(TOKEN, repr(self.events()))
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            journal = storage.catalog_operations.get(result.operation_id)
            self.assertRegex(
                journal.terminal_fact["response_admission_digest"], r"^sha256:[0-9a-f]{64}$"
            )
            self.assertEqual(
                storage.recipient_acceptance.get(
                    static_mcp_recipient_acceptance_id(**self.query)
                ).payload["state"],
                "accepted",
            )

    def consent(self):
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            return storage.recipient_acceptance.get(
                static_mcp_recipient_acceptance_id(**self.query)
            )

    def test_reflection_commits_rejection_and_invalidation_and_duplicate_does_not_retry(self):
        self.prepare(static=True)
        with fault_server(
            self.http, lambda body, _: reply(body, {"tools": [tool() | {"description": TOKEN}]})
        ) as seen:
            result = self.discovery.discover_command(**self.body)
        self.assertEqual(
            (result.status, result.dispatch_status, result.diagnostic_code),
            ("rejected", "started", "credential_reflection_blocked"),
        )
        self.assertEqual(len(seen), 1)
        self.assertIsNone(result.response)
        self.assertEqual(self.consent().payload["state"], "invalidated")
        self.assertEqual(self.discovery._read(result.operation_id).state, "rejected")
        before = self.events()
        with self.no_catalog_network():
            repeated = self.discovery.discover_command(**self.body)
        self.assertTrue(repeated.duplicate)
        self.assertEqual(self.events(), before)
        self.assertNotIn(TOKEN, repr(before))

    def test_failed_reflection_pair_rolls_back_consent_and_preserves_uncertain_dispatch(self):
        self.prepare(static=True)
        provider, calls = self.discovery._provider, []

        class FailedRejection:
            def phase_session(self, **values):
                return provider.phase_session(**values)

            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:

                    def fail(**fields):
                        calls.append(fields["diagnostic_code"])
                        raise ValueError("synthetic rejection failure")

                    with patch.object(storage.catalog_operations, "reject", fail):
                        yield storage

        self.discovery._provider = FailedRejection()
        with fault_server(
            self.http, lambda body, _: reply(body, {"tools": [tool() | {"description": TOKEN}]})
        ) as seen:
            result = self.discovery.discover_command(**self.body)
        self.assertEqual((result.status, result.dispatch_status), ("unavailable", "unknown"))
        self.assertEqual(len(seen), 1)
        self.assertIsNone(result.response)
        self.assertEqual(calls, ["credential_reflection_blocked"])
        self.assertEqual(self.consent().payload["state"], "accepted")
        self.assertEqual(self.discovery._read(result.operation_id).state, "dispatch_started")
        self.assertTrue(self.discovery._closed.is_set())

    def test_lost_marker_ack_never_reads_a_secret_or_sends_request_bytes(self):
        self.prepare(static=True)
        lost = self.enterContext(
            lose_catalog_writer_acknowledgement(self.discovery, "dispatch_started")
        )
        with fault_server(self.http, lambda body, _: reply(body, {"tools": []})) as seen:
            result = self.discovery.discover_command(**self.body)
        self.assertEqual(lost, [result.operation_id])
        self.assertEqual((result.status, result.dispatch_status), ("rejected", "started"))
        self.assertEqual(seen, [])
        self.assertEqual(self.vault.read_refs, [])
        self.assertIsNone(result.response)

    def test_lost_observation_ack_keeps_only_durable_metadata_and_no_recovered_content(self):
        self.prepare()
        lost = self.enterContext(lose_catalog_writer_acknowledgement(self.discovery, "observed"))
        with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen:
            result = self.discovery.discover_command(**self.body)
        self.assertEqual(lost, [result.operation_id])
        self.assertEqual(len(seen), 1)
        self.assertEqual((result.status, result.dispatch_status), ("unavailable", "started"))
        self.assertIsNone(result.response)
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.discovery.observation(operation_id=result.operation_id)
        with self.no_catalog_network():
            duplicate = self.discovery.discover_command(**self.body)
        self.assertEqual(duplicate.status, "observed")
        self.assertTrue(duplicate.duplicate)
        self.assertIsNone(duplicate.response)

    def test_lost_command_receipt_ack_removes_live_content_and_duplicate_never_replays(self):
        self.prepare()
        with self.reopen().session(readonly=True) as storage:
            registry = type(storage.idempotency)
        original, lost = registry.get, []

        def lose_completed_read(store, **values):
            receipt = original(store, **values)
            if (
                receipt is not None
                and receipt.idempotency_key == self.body["idempotency_key"]
                and receipt.state.value == "completed"
                and store._transactions._scope is None
            ):
                lost.append(receipt.invocation_id)
                raise RuntimeError("synthetic independent receipt acknowledgement loss")
            return receipt

        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen,
            patch.object(registry, "get", lose_completed_read),
            self.assertRaises(RemoteCatalogDiscoveryOutcomeUnknown),
        ):
            self.discovery.discover_command(**self.body)
        self.assertEqual(len(seen), 1)
        with self.no_catalog_network():
            duplicate = self.discovery.discover_command(**self.body)
        self.assertEqual(lost, [duplicate.operation_id])
        self.assertEqual(duplicate.status, "observed")
        self.assertTrue(duplicate.duplicate)
        self.assertIsNone(duplicate.response)
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.discovery.observation(operation_id=duplicate.operation_id)

    def test_cleared_saved_selection_before_marker_prevents_vault_and_request(self):
        self.prepare(static=True)
        mark = self.discovery._mark

        def clear(context):
            self.authority.clear_client_selection(
                **self.query,
                expected_revision=self.review.selection_revision,
                idempotency_key=str(uuid4()),
                command_origin="local.cli",
            )
            return mark(context)

        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})) as seen,
            patch.object(self.discovery, "_mark", clear),
        ):
            result = self.discovery.discover_command(**self.body)
        self.assertEqual((result.status, result.dispatch_status), ("rejected", "not_started"))
        self.assertEqual(seen, [])
        self.assertEqual(self.vault.read_refs, [])

    def test_pinned_saved_readiness_retains_original_expiry_and_never_recovers_contents(self):
        self.prepare()
        with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})):
            result = self.discovery.discover_command(**self.body)
        item, revision = self.discovery._binding_observation(result.operation_id)
        snapshot = item.requirement.saved_selection.payload["remote_client_options_snapshot_id"]
        fresh = RemoteCatalogDiscovery(authority=self.authority)
        self.addCleanup(fresh.close)
        with self.no_catalog_network():
            saved = fresh._saved_binding_observation_at(revision, snapshot)
            self.assertEqual(saved.journal, item.journal)
            self.assertEqual(saved.readiness_revision, revision)
            expiry = result.expires_at_epoch_ms
            with patch("time.time_ns", return_value=expiry * 1_000_000):
                with self.assertRaises(RemoteCatalogReadinessExpired):
                    fresh._saved_binding_observation_at(revision, snapshot)
                historical = fresh._saved_run_source_observation_at(
                    revision, snapshot, readiness_revision=revision
                )
            self.assertEqual(historical.expires_at_epoch_ms, expiry)
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            fresh.observation(operation_id=result.operation_id)

    def test_real_http_command_and_latest_projection_use_selected_journal(self):
        self.prepare()
        endpoint = AppRemoteToolEndpoint(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            presenter_registry=self.presenters,
            storage_provider=self.reopen(),
        )
        self.addCleanup(endpoint.close)
        client = http.TestClient(
            http.create_asgi_app(
                services=http.HttpServices(
                    status_service=http.StaticStatusService(http.KernelStatus(checks=())),
                    local_http_command_authority_verifier=http.FakeAuthorityVerifier(allowed=True),
                    remote_tool_endpoint=endpoint,
                )
            ),
            headers=http.AUTHORIZATION,
        )
        self.addCleanup(client.close)
        base = "/api/v1/agent-tool-remote-sources/" + self.query["source_id"]
        query = {"connection_id": self.connection.connection_id}
        reviewed = client.get(base + "/catalog-authority", params=query)
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        review = reviewed.json()
        body = query | dict(
            authority_requirement_id=review["authority_requirement_id"],
            expected_selection_revision=review["selection_revision"],
            expected_grant_revision=review["grant_revision"],
            idempotency_key=str(uuid4()),
        )
        with fault_server(
            self.http, lambda request, _: reply(request, {"tools": [tool()]})
        ) as seen:
            response = client.post(base + "/catalog-operations", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(seen), 1)
        operation = response.json()
        self.assertEqual(operation["status"], "observed")
        with self.no_catalog_network():
            duplicate = client.post(base + "/catalog-operations", json=body)
            latest = client.get(base + "/catalog-operations", params=query)
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(latest.status_code, 200, latest.text)


class SQLiteCatalogDiscoveryTests(SelectedCatalogDiscoveryContract, unittest.TestCase):
    setUp = grants.SQLiteCatalogGrantTests.setUp
    reopen = grants.SQLiteCatalogGrantTests.reopen


class OracleCatalogDiscoveryTests(SelectedCatalogDiscoveryContract, OracleRestoreFixture):
    fixture_type = OracleRestoreFixture
    reopen = _NativeClientSelectionReads.reopen

    def setUp(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider

        _NativeClientSelectionReads.setUp(self)
        self.database_endpoint = self.fixture.runtime.host, self.fixture.runtime.port
        self.provider = select_initialized_native_provider(
            self, self.provider, engine="oracle", identity=self.fixture.identity
        )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCatalogDiscoveryTests(SelectedCatalogDiscoveryContract, unittest.TestCase):
    setUp = grants.PostgreSQLCatalogGrantTests.setUp
    reopen = grants.PostgreSQLCatalogGrantTests.reopen

    def test_native_oauth_metadata_requires_selected_authorization(self):
        self.prepare()
        selected = self.authority._require(self.review.authority_requirement_id).selection
        with self.assertRaisesRegex(ValueError, "oauth_resource_authorization_unavailable"):
            self.authority._oauth(selected)
