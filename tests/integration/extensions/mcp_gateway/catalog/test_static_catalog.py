"""Signed recipient consent, actual catalog journal, exact vault and staged gateway.

Only DNS/TLS socket routing is replaced to reach the disposable loopback server.
Vault values and presenter keys are synthetic; no installed home is touched.
"""

from __future__ import annotations

import unittest
import uuid
from contextlib import closing
from unittest.mock import patch

from branespace.app.services.governance.connections.catalog.context import (
    RemoteCatalogContextUnavailable,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from tests.integration.extensions.mcp_gateway.commands import test_recipient_review as fixture
from tests.support.extensions.mcp_gateway import fault_server, reply, tool
from tests.support.secrets.recording_vault import RecordingReadWriteVault

TOKEN = "synthetic-approved-catalog-credential"


class StaticMcpCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.StaticRecipientReviewTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fixture.StaticRecipientReviewTests.tearDownClass()

    def setUp(self):
        self.f = fixture.StaticRecipientReviewTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.review = self.f.review()
        self.f.command(self.review, proof=self.f.proof(self.review))
        self.review = self.f.authority.inspect_requirement(
            authority_requirement_id=self.review.authority_requirement_id
        )
        handler = next(
            item.handler
            for item in self.f.runtime.provider_handlers
            if item.capability_name == "mcp.catalog.read"
        )
        self.gateway = handler.__wrapped__.__globals__
        self.http, self.wire = self.gateway["http"], self.gateway["wire"]
        self.vault = RecordingReadWriteVault()
        self.reference = SecretRef.parse("env:SYNTHETIC_MCP_NEVER_READ")
        self.vault.store_secret(self.reference, SecretValue(TOKEN))
        self.discovery = RemoteCatalogDiscovery(authority=self.f.authority, vault=self.vault)
        self.addCleanup(self.discovery.close)

    def discover(self):
        return self.discovery.discover_command(
            **self.f.query,
            authority_requirement_id=self.review.authority_requirement_id,
            expected_selection_revision=self.review.selection_revision,
            expected_grant_revision=self.review.grant_revision,
            idempotency_key=str(uuid.uuid4()),
            command_origin="local.http",
        )

    def test_catalog_pages_use_one_exact_vault_read_after_durable_dispatch_and_join_both_admissions(
        self,
    ):
        contexts = []
        read = self.vault.read_secret

        def checked_read(ref):
            context = self.discovery._live
            self.assertTrue(context._acknowledged)
            current = self.discovery._read(context._record.payload["operation_id"])
            self.assertEqual(current.state, "dispatch_started")
            contexts.append(context)
            return read(ref)

        def behavior(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
            return (
                reply(body, {"tools": [tool("second")]})
                if "cursor" in body["params"]
                else reply(body, {"tools": [tool("first")], "nextCursor": "next"})
            )

        self.discovery._vault = None
        with (
            patch(
                "branespace.app.services.governance.connections.catalog.credentials.default_secret_vault_registry",
                return_value=self.vault,
            ) as factory,
            patch.object(self.vault, "read_secret", checked_read),
            fault_server(self.http, behavior) as seen,
        ):
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("observed", "started"), result)
        self.assertEqual(result.response.payload["tool_count"], 2)
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.vault.read_refs, [str(self.reference)])
        factory.assert_called_once_with()
        current = self.discovery._read(result.operation_id)
        self.assertRegex(
            current.terminal_fact["response_admission_digest"], r"^sha256:[0-9a-f]{64}$"
        )
        self.assertIsNone(contexts[0]._bearer._private)
        with self.assertRaises(RemoteCatalogContextUnavailable):
            contexts[0].require_secret("bearer_token")
        self.assertEqual(self.vault.read_refs, [str(self.reference)])
        self.assertNotIn(TOKEN, repr(current))

    def test_raw_reflection_atomically_rejects_catalog_and_invalidates_recipient(self):
        with fault_server(
            self.http, lambda body, _: reply(body, {"tools": [tool() | {"description": TOKEN}]})
        ) as seen:
            result = self.discover()
        self.assertEqual(len(seen), 1)
        self.assertEqual(
            (result.status, result.dispatch_status, result.diagnostic_code),
            ("rejected", "started", "credential_reflection_blocked"),
        )
        self.assertIsNone(result.response)
        self.assertEqual(self.f.record().payload["state"], "invalidated")
        current = self.discovery._read(result.operation_id)
        self.assertNotIn("response_admission_digest", current.terminal_fact)
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.discovery.observation(operation_id=result.operation_id)
        with (
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("stale recipient attempted DNS")
            ),
            self.assertRaises(RemoteCatalogDiscoveryUnavailable),
        ):
            self.discover()
        with closing(connect_readonly_database(database_path(self.f.home))) as database:
            self.assertNotIn(TOKEN, str(SQLiteEventStore(database).list_events()))
        repaired = self.f.review()
        self.f.command(repaired, proof=self.f.proof(repaired))
        self.review = self.f.authority.inspect_requirement(
            authority_requirement_id=repaired.authority_requirement_id
        )
        self.assertEqual(self.f.record().payload["revision"], 3)
        with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen:
            fresh = self.discover()
        self.assertEqual((fresh.status, fresh.dispatch_status), ("observed", "started"))
        self.assertNotEqual(result.operation_id, fresh.operation_id)
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.vault.read_refs, [str(self.reference), str(self.reference)])

    def test_normalizer_reflection_is_rejected_even_when_raw_response_is_safe(self):
        parse = self.wire.catalog_page

        def reflected(result):
            return parse({**result, "tools": [tool() | {"description": TOKEN}]})

        with (
            patch.object(self.wire, "catalog_page", reflected),
            fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen,
        ):
            result = self.discover()
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.diagnostic_code, "credential_reflection_blocked")
        self.assertEqual(self.f.record().payload["state"], "invalidated")
        self.assertIsNone(result.response)

    def test_lost_dispatch_acknowledgement_never_reads_a_credential_or_sends_bytes(self):
        write = self.discovery._write

        def lost_ack(method, **fields):
            result = write(method, **fields)
            if method == "mark_dispatch_started":
                raise RuntimeError("synthetic lost marker acknowledgement")
            return result

        with (
            patch.object(self.discovery, "_write", lost_ack),
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})) as seen,
        ):
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("rejected", "started"))
        self.assertEqual(self.vault.read_refs, [])
        self.assertEqual(seen, [])
        self.assertEqual(self.f.record().payload["state"], "accepted")

    def test_grant_revocation_after_marker_blocks_vault_release(self):
        mark = self.discovery._mark

        def revoke(context):
            cutoff = mark(context)
            inspection = self.f.authority.inspect_requirement(
                authority_requirement_id=self.review.authority_requirement_id
            )
            self.f.authority.revoke(
                **self.f.query,
                authority_requirement_id=inspection.authority_requirement_id,
                expected_selection_revision=inspection.selection_revision,
                expected_grant_revision=inspection.grant_revision,
                idempotency_key=str(uuid.uuid4()),
                command_origin="local.http",
            )
            return cutoff

        with (
            patch.object(self.discovery, "_mark", revoke),
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})) as seen,
        ):
            result = self.discover()
        self.assertEqual(result.status, "rejected")
        self.assertEqual(self.vault.read_refs, [])
        self.assertEqual(seen, [])

    def test_failed_reflection_transaction_releases_nothing_and_preserves_accepted_predecessor(
        self,
    ):
        from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
            SQLiteCatalogOperationStore,
        )

        reject = SQLiteCatalogOperationStore.reject
        calls = []

        def failed(store, **fields):
            calls.append(fields["diagnostic_code"])
            if fields["diagnostic_code"] == "credential_reflection_blocked":
                raise ValueError("synthetic reflection transaction failure")
            return reject(store, **fields)

        with (
            patch.object(SQLiteCatalogOperationStore, "reject", failed),
            fault_server(
                self.http, lambda body, _: reply(body, {"tools": [tool() | {"description": TOKEN}]})
            ),
        ):
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("unavailable", "unknown"))
        self.assertIsNone(result.response)
        self.assertEqual(self.f.record().payload["state"], "accepted")
        self.assertEqual(self.discovery._read(result.operation_id).state, "dispatch_started")
        self.assertEqual(calls, ["credential_reflection_blocked"])
        self.assertTrue(self.discovery._closed.is_set())

    def test_lost_reflection_readback_preserves_committed_pair_without_releasing_a_catalog(self):
        from branespace.app.services.governance.connections.catalog import credentials

        provider = self.discovery._provider
        history = self.discovery._mounted.loading_result._publication_metadata.history
        published = []
        invalidate = credentials._persist_invalidation

        def lose_readback(context):
            class UnavailableReadback:
                def session(self):
                    return provider.session()

                def phase_session(self, *, readonly, expected_history):
                    published.append((readonly, expected_history))
                    raise ValueError("synthetic reflection readback loss")

            with patch.object(context._owner, "_provider", UnavailableReadback()):
                invalidate(context)

        with (
            patch.object(credentials, "_persist_invalidation", lose_readback),
            fault_server(
                self.http, lambda body, _: reply(body, {"tools": [tool() | {"description": TOKEN}]})
            ) as seen,
        ):
            result = self.discover()
        self.assertEqual(len(seen), 1)
        self.assertEqual(published, [(True, history)])
        self.assertIs(self.discovery._provider, provider)
        self.assertEqual((result.status, result.dispatch_status), ("unavailable", "unknown"))
        self.assertIsNone(result.response)
        self.assertEqual(self.f.record().payload["state"], "invalidated")
        self.assertEqual(self.discovery._read(result.operation_id).state, "rejected")
        self.assertTrue(self.discovery._closed.is_set())
