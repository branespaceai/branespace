"""Canonical recipient metadata; presenter/provider selection remains synthetic here."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from branespace.app.services.governance.connections import create_connection
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.connections.recipient_acceptance import (
    RecipientAcceptanceConflict,
    SQLiteRecipientAcceptanceStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_client_selections import (
    SQLiteRemoteClientSelectionStore,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.credential_response_policy import (
    BEARER_RESPONSE_GUARD_DIGEST,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.tools.agent.authority.scopes import McpAuthorityScope
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_CALLER_PLUGIN_ID,
)
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENTS,
    static_mcp_recipient_acceptance_id,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.tools.agent.test_binding_authority import (
    mcp_scope_payload,
    remote_binding_payload,
)
from tests.contract.tools.remote.test_recipient_acceptance import DIGEST, recipient_record
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import load_gateway
from tests.support.substrate.home import sqlite_storage_provider

OWNER = "ai.branespace.integration.mcp"


class RecipientAcceptancePersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        runtime, _ = load_gateway(cls.root, include_sources=True, include_catalog_caller=True)
        runtime.close()
        cls.home, cls.roots = cls.root / "home", (cls.root / "plugins",)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.connection = create_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id=OWNER + ".static_bearer",
            display_name="Disposable recipient",
            settings={"endpoint": "https://mcp.example/endpoint"},
            secret_refs={"bearer_token": "os:disposable.mcp.bearer_token"},
            command_origin="local.cli",
        )
        self.path = database_path(self.home)
        self.acceptance = self.current_record()

    def current_record(self, **changes):
        with closing(connect_existing_database(self.path)) as database:
            connection, revision = SQLiteConnectionStore(database).get_active_with_event_revision(
                self.connection.connection_id
            )
            event_id = SQLiteRemoteClientSelectionStore(
                database, transactions=SQLiteUnitOfWork(database)
            ).connection_event_id(revision)
        source = OWNER + ".source.static_bearer"
        return recipient_record(
            **(
                {
                    "acceptance_id": static_mcp_recipient_acceptance_id(
                        connection_id=connection.connection_id, source_id=source
                    ),
                    "source_id": source,
                    "connection_id": connection.connection_id,
                    "connection_revision": revision,
                    "connection_event_id": event_id,
                    "connection_binding_digest": connection_binding_digest(connection),
                    "bearer_response_guard_digest": BEARER_RESPONSE_GUARD_DIGEST,
                }
                | changes
            )
        )

    def grant(self, database, transactions, scope, record):
        payload = mcp_scope_payload(remote_binding_payload("static_bearer"), invoke=False) | {
            "remote_source_id": record.payload["source_id"],
            "remote_source_binding_digest": record.payload["source_binding_digest"],
            "remote_client_binding_digest": record.payload["client_binding_digest"],
            "connection_binding_digest": record.payload["connection_binding_digest"],
            "bearer_response_guard_digest": record.payload["bearer_response_guard_digest"],
            "recipient_confidentiality_acceptance_digest": record.digest,
        }
        authority = McpAuthorityScope("mcp.catalog.read.authority_scope.v1", payload)
        grant = ScopedPermissionGrant(
            CATALOG_CALLER_PLUGIN_ID,
            "mcp.catalog.read",
            RiskClass.HIGH,
            authority.schema_id,
            authority.digest,
        )
        service = ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(database),
            events=SQLiteEventStore(database),
            transactions=transactions,
        )
        service.grant_in_current_transaction(
            scope=scope,
            **asdict(grant),
            authority_scope=authority.payload,
            actor_id="local.node.operator",
        )
        _, revision = SQLiteScopedPermissionGrantStore(database).get_current_with_event_revision(
            **asdict(grant)
        )
        event_id = database.execute(
            "SELECT id FROM events WHERE sequence = ?", (revision,)
        ).fetchone()["id"]
        return event_id, grant

    def accept(self, replacement=None, expected=None):
        replacement = replacement or self.acceptance
        with closing(connect_existing_database(self.path)) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRecipientAcceptanceStore(database, transactions=transactions)
            with transactions.transaction() as scope:
                event_id, _ = self.grant(database, transactions, scope, replacement)
                result = store.accept(
                    scope=scope,
                    expected=expected,
                    replacement=replacement,
                    presenter_origin="cli_tty",
                    presenter_decision_proof_digest=DIGEST,
                    catalog_grant_event_id=event_id,
                )
        return result

    def read(self, *, current=False, record=None):
        record = record or self.acceptance
        with closing(connect_existing_database(self.path)) as database:
            store = SQLiteRecipientAcceptanceStore(
                database, transactions=SQLiteUnitOfWork(database)
            )
            return (
                store.require_current(record)
                if current
                else store.get(record.payload["acceptance_id"])
            )

    def invalidate(self, expected=None):
        with closing(connect_existing_database(self.path)) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRecipientAcceptanceStore(database, transactions=transactions)
            with transactions.transaction() as scope:
                return store.invalidate(scope=scope, expected=expected or self.acceptance)

    def test_grant_and_acceptance_commit_with_branes_and_causal_relation_and_reopen_as_metadata(
        self,
    ):
        before = last_event_sequence(self.home)
        self.assertIsNone(self.read())
        self.assertEqual(self.accept(), self.acceptance)
        self.assertEqual(last_event_sequence(self.home), before + 2)
        self.assertEqual(self.read(current=True), self.acceptance)
        with closing(connect_existing_database(self.path)) as database:
            relation = SQLiteRelationStore(database).get_relation(self.acceptance.relation_id)
            self.assertEqual(relation.participants, self.acceptance.relation_participants)
            event = SQLiteEventStore(database).get_event(relation.source_event_id)
            self.assertEqual(event.event_type, RECIPIENT_ACCEPTANCE_EVENTS[0])
            self.assertEqual(event.payload["acceptance_digest"], self.acceptance.digest)
            grant_event = SQLiteEventStore(database).get_event(
                event.payload["catalog_grant_event_id"]
            )
            self.assertLess(grant_event.sequence, event.sequence)
            self.assertEqual(
                grant_event.payload["authority_scope"][
                    "recipient_confidentiality_acceptance_digest"
                ],
                self.acceptance.digest,
            )

    def test_invalidation_survives_reopen_and_old_regrant_cannot_restore_currentness(self):
        self.accept()
        invalidated = self.invalidate()
        before = last_event_sequence(self.home)
        self.assertEqual(self.invalidate(), invalidated)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertEqual(self.read(), invalidated)
        with self.assertRaises(RecipientAcceptanceConflict):
            self.read(current=True)
        with closing(connect_existing_database(self.path)) as database:
            transactions = SQLiteUnitOfWork(database)
            with transactions.transaction() as scope:
                self.grant(database, transactions, scope, self.acceptance)
        with self.assertRaises(RecipientAcceptanceConflict):
            self.read(current=True)
        repaired = self.current_record(revision=3)
        self.accept(repaired, invalidated)
        self.assertEqual(self.read(current=True, record=repaired), repaired)
        with self.assertRaises(RecipientAcceptanceConflict):
            self.invalidate(self.acceptance)
        self.assertEqual(self.read(), repaired)
        self.assertNotEqual(self.acceptance.digest, repaired.digest)
