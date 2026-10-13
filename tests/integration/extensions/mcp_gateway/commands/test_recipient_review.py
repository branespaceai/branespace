from __future__ import annotations

import asyncio
import base64
import hmac
import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.governance.connections import create_connection, update_connection
from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthority,
    RemoteCatalogAuthorityUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.app.services.governance.local_access.web_shell_presenter.recipient_proof import (
    STATIC_MCP_RECIPIENT_PROOF_SCHEMA_ID,
    StaticMcpRecipientProof,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.connections.recipient_acceptance import (
    SQLiteRecipientAcceptanceStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    static_mcp_recipient_acceptance_id,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import load_gateway, save_client_selection
from tests.support.substrate.home import sqlite_storage_provider

OWNER = "ai.branespace.integration.mcp"
ORIGIN = "http://127.0.0.1:8766"


class StaticRecipientReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name).resolve()
        cls.runtime, _ = load_gateway(cls.root, include_sources=True, include_catalog_caller=True)
        cls.home, cls.roots = cls.root / "home", (cls.root / "plugins",)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.generation = str(uuid.uuid4())
        self.clock = [10.0]
        self.mounted = mount_plugin_runtime(
            home=self.home, loading_result=self.runtime, source_roots=self.roots
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        scope = "app_home:" + str(self.home)
        self.presenters = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.generation,
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        self.addCleanup(self.presenters.close)
        self.session = self.presenters.redeem(
            bootstrap=WebShellPresenterBootstrap(self.presenters.handoff_code),
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=self.generation,
        )
        self.authority = RemoteCatalogAuthority(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            presenter_registry=self.presenters,
            monotonic=lambda: self.clock[0],
        )
        self.addCleanup(self.authority.close)
        self.connection = create_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id=OWNER + ".static_bearer",
            display_name="Synthetic recipient",
            settings={"endpoint": "https://mcp.example/endpoint"},
            secret_refs={"bearer_token": "env:SYNTHETIC_MCP_NEVER_READ"},
            command_origin="local.cli",
        )
        self.query = {
            "source_id": OWNER + ".source.static_bearer",
            "connection_id": self.connection.connection_id,
        }
        save_client_selection(
            self.authority, query=self.query, options=self.authority.client_options(**self.query)
        )

    def review(self):
        return self.authority.inspect_saved(**self.query)

    def proof(self, inspection, **changes):
        review = inspection.recipient_review
        unsigned = {
            "schema_id": STATIC_MCP_RECIPIENT_PROOF_SCHEMA_ID,
            "schema_version": 1,
            "presenter_session_id": self.session.presenter_session_id,
            "host_generation_id": self.generation,
            "target_kind": "static_mcp_recipient",
            "authority_requirement_id": review["authority_requirement_id"],
            "decision": "accept",
            "canonical_request_digest": review["canonical_request_digest"],
            "trusted_rendering_digest": review["trusted_rendering_digest"],
            "fingerprint": review["fingerprint"],
            "actor_id": self.session.actor_id,
            "authority_scope": self.session.authority_scope,
            "shell_origin": ORIGIN,
            "issued_at": max(review["issued_at"], self.session.issued_at),
            "expires_at": review["expires_at"],
            **changes,
        }
        provisional = StaticMcpRecipientProof({**unsigned, "mac": "hmac-sha256:" + "0" * 64})
        key = base64.urlsafe_b64decode(self.session.presenter_session_key + "=")
        return {
            **unsigned,
            "mac": "hmac-sha256:" + hmac.digest(key, provisional.mac_preimage(), "sha256").hex(),
        }

    def command(self, inspection, *, proof=None, key=None):
        return self.authority.authorize(
            **self.query,
            authority_requirement_id=inspection.authority_requirement_id,
            expected_selection_revision=inspection.selection_revision,
            expected_grant_revision=inspection.grant_revision,
            idempotency_key=key or str(uuid.uuid4()),
            command_origin="local.http",
            presenter_proof=proof,
        )

    def record(self):
        with closing(connect_existing_database(database_path(self.home))) as database:
            return SQLiteRecipientAcceptanceStore(
                database, transactions=SQLiteUnitOfWork(database)
            ).get(static_mcp_recipient_acceptance_id(**self.query))

    def test_exact_signed_review_atomically_publishes_acceptance_and_grant_without_effect(self):
        before = last_event_sequence(self.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("review did DNS")):
            reviewed = self.review()
            self.assertEqual(last_event_sequence(self.home), before)
            self.assertIsNone(self.record())
            self.assertIn(
                "do not guarantee credential confidentiality",
                reviewed.recipient_review["rendering"],
            )
            self.assertNotIn("SYNTHETIC_MCP_NEVER_READ", str(asdict(reviewed)))
            proof = self.proof(reviewed)
            self.assertFalse(self.command(reviewed, proof=proof).duplicate)
        current = self.record()
        self.assertEqual(current.digest, reviewed.recipient_review["acceptance_digest"])
        next_review = self.review()
        self.assertEqual(next_review.grant_status, "active")
        self.assertEqual(next_review.recipient_review["acceptance_digest"], current.digest)
        with closing(connect_existing_database(database_path(self.home))) as database:
            events = SQLiteEventStore(database).list_events_by_type(
                event_types=("kernel.agent_tool.recipient_acceptance.accepted",)
            )
            event = next(
                item
                for item in events
                if item.payload["acceptance_id"] == current.payload["acceptance_id"]
            )
            self.assertEqual(
                event.payload["presenter_decision_proof_digest"],
                StaticMcpRecipientProof(proof).digest,
            )
            grant_event = SQLiteEventStore(database).get_event(
                event.payload["catalog_grant_event_id"]
            )
            self.assertLess(grant_event.sequence, event.sequence)

    def test_bearer_only_forged_target_mac_generation_and_origin_cannot_accept(self):
        reviewed = self.review()
        before = last_event_sequence(self.home)
        bad = [
            None,
            self.proof(reviewed, host_generation_id=str(uuid.uuid4())),
            self.proof(reviewed, shell_origin="http://127.0.0.1:8767"),
            self.proof(reviewed, canonical_request_digest="sha256:" + "b" * 64),
            self.proof(reviewed) | {"mac": "hmac-sha256:" + "0" * 64},
        ]
        for proof in bad:
            with (
                self.subTest(proof=proof is None),
                self.assertRaises(RemoteCatalogAuthorityUnavailable),
            ):
                self.command(reviewed, proof=proof)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertIsNone(self.record())
        self.command(reviewed, proof=self.proof(reviewed))

    def test_connection_update_after_review_cannot_accept(self):
        reviewed = self.review()
        update_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_id=self.connection.connection_id,
            display_name="Changed connection",
            settings={"endpoint": "https://mcp.example/endpoint"},
            secret_refs={"bearer_token": "env:SYNTHETIC_MCP_NEVER_READ"},
            command_origin="local.cli",
        )
        before = last_event_sequence(self.home)
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command(reviewed, proof=self.proof(reviewed))
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertIsNone(self.record())

    def test_consumed_nonce_survives_atomic_write_failure(self):
        reviewed, before = self.review(), last_event_sequence(self.home)
        proof = self.proof(reviewed)
        with (
            patch.object(
                SQLiteRelationStore, "create_relation", side_effect=ValueError("fixture failure")
            ),
            self.assertRaises(RemoteCatalogAuthorityUnavailable),
        ):
            self.command(reviewed, proof=proof)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertIsNone(self.record())
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command(reviewed, proof=proof)
        fresh = self.review()
        self.command(fresh, proof=self.proof(fresh))

    def test_duplicate_does_not_repair_reflection_and_new_review_requires_fresh_acceptance(self):
        reviewed = self.review()
        proof, key = self.proof(reviewed), str(uuid.uuid4())
        self.command(reviewed, proof=proof, key=key)
        accepted = self.record()
        with closing(connect_existing_database(database_path(self.home))) as database:
            transactions = SQLiteUnitOfWork(database)
            with transactions.transaction() as scope:
                SQLiteRecipientAcceptanceStore(database, transactions=transactions).invalidate(
                    scope=scope, expected=accepted
                )
        before = last_event_sequence(self.home)
        self.assertTrue(self.command(reviewed, proof=proof, key=key).duplicate)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertEqual(self.record().payload["state"], "invalidated")
        fresh = self.review()
        self.assertEqual(fresh.grant_status, "missing")
        self.assertNotEqual(fresh.grant, reviewed.grant)
        self.command(fresh, proof=self.proof(fresh))
        self.assertEqual(self.record().payload["revision"], 3)

    def test_expired_review_or_closed_presenter_cannot_accept(self):
        reviewed = self.review()
        proof = self.proof(reviewed)
        self.clock[0] += 61
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command(reviewed, proof=proof)
        fresh = self.review()
        self.presenters.close()
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command(fresh, proof=self.proof(fresh))
        self.assertIsNone(self.record())

    def test_normal_http_composition_requires_the_signed_recipient_proof(self):
        from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
            AppFunctionToolPresetEndpoint,
        )

        from .test_http_client_selection import (
            RemoteClientHttpTests,
        )

        profiles = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(self.home),
            app_home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            presenter_registry=self.presenters,
            shell_origin=ORIGIN,
        )
        self.addCleanup(profiles.close)
        client = RemoteClientHttpTests.http(self, profiles)
        route = (
            "/api/v1/agent-tool-remote-sources/" + self.query["source_id"] + "/catalog-authority"
        )
        before = last_event_sequence(self.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("recipient review did DNS")):
            response = client.get(route, params={"connection_id": self.connection.connection_id})
            self.assertEqual(response.status_code, 200, response.text)
            review = response.json()
            self.assertEqual(review["authentication_class"], "static_bearer")
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(last_event_sequence(self.home), before)
            body = {
                "connection_id": self.connection.connection_id,
                **{key: review[key] for key in ("authority_requirement_id",)},
                "expected_selection_revision": review["selection_revision"],
                "expected_grant_revision": review["grant_revision"],
                "idempotency_key": str(uuid.uuid4()),
            }
            refused = client.put(route, json=body)
            self.assertNotEqual(refused.status_code, 200)
            self.assertEqual(last_event_sequence(self.home), before)
            body["presenter_proof"] = self.proof(
                SimpleNamespace(recipient_review=review["recipient_review"])
            )
            granted = client.put(route, json=body)
            self.assertEqual(granted.status_code, 200, granted.text)
            self.assertIsNotNone(self.record())
            self.assertNotIn("recipient_review", granted.json())
            self.assertNotIn("mac", granted.text)
