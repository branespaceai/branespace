"""Canonical recipient metadata; presenter/provider selection remains synthetic here."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.connections import create_connection, update_connection
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.connections.recipient_acceptance import (
    RecipientAcceptanceConflict,
    RecipientAcceptancePersistenceError,
    SQLiteRecipientAcceptanceStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    CatalogPersistenceUnavailable,
    SQLiteCatalogOperationStore,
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
from branespace.kernel.domain.tools.remote.catalog import McpCatalogReadResponse
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_CALLER_PLUGIN_ID,
    CatalogOperationRecord,
)
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENTS,
    StaticMcpRecipientAcceptance,
    recipient_accepted_event,
    static_mcp_recipient_acceptance_id,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.tools.agent.test_binding_authority import (
    mcp_scope_payload,
    remote_binding_payload,
)
from tests.contract.tools.remote.test_catalog_operations import record_payload
from tests.contract.tools.remote.test_mcp_contracts import catalog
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

    def test_connection_change_fences_currentness_but_preserves_inspection_and_exact_invalidation(
        self,
    ):
        self.accept()
        update_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_id=self.connection.connection_id,
            display_name="Changed recipient",
            settings={"endpoint": "https://mcp.example/changed"},
            secret_refs={"bearer_token": "os:disposable.mcp.bearer_token"},
            command_origin="local.cli",
        )
        with self.assertRaises(RecipientAcceptanceConflict):
            self.read(current=True)
        self.assertEqual(self.read(), self.acceptance)
        invalidated = self.invalidate()
        repaired = self.current_record(revision=3)
        self.assertNotEqual(
            repaired.payload["connection_revision"], self.acceptance.payload["connection_revision"]
        )
        self.accept(repaired, invalidated)
        self.assertEqual(self.read(current=True, record=repaired), repaired)

    def test_grant_and_acceptance_rollback_together_when_relation_publication_fails(self):
        before = last_event_sequence(self.home)
        with (
            patch.object(
                SQLiteRelationStore,
                "create_relation",
                side_effect=RuntimeError("fixture write failure"),
            ),
            self.assertRaisesRegex(RuntimeError, "fixture write failure"),
        ):
            self.accept()
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertIsNone(self.read())
        self.assertEqual(self.accept(), self.acceptance)

    def test_invalidation_savepoint_rolls_back_a_partially_appended_event_even_when_caller_catches(
        self,
    ):
        self.accept()
        before = last_event_sequence(self.home)
        with closing(connect_existing_database(self.path)) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRecipientAcceptanceStore(database, transactions=transactions)
            append = store._events.append

            def fail_after_append(**values):
                append(**values)
                raise RuntimeError("fixture write failure")

            with transactions.transaction() as scope:
                with (
                    patch.object(store._events, "append", fail_after_append),
                    self.assertRaises(RuntimeError),
                ):
                    store.invalidate(scope=scope, expected=self.acceptance)
                self.assertEqual(
                    store.get(self.acceptance.payload["acceptance_id"]), self.acceptance
                )
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertEqual(self.read(current=True), self.acceptance)

    def test_missing_wrong_or_revoked_catalog_grant_cannot_admit_a_recipient(self):
        other = StaticMcpRecipientAcceptance(
            dict(self.acceptance.payload, trusted_rendering_digest="sha256:" + "2" * 64)
        )
        for mode in ("missing", "wrong", "revoked"):
            with self.subTest(mode=mode), closing(connect_existing_database(self.path)) as database:
                transactions = SQLiteUnitOfWork(database)
                store = SQLiteRecipientAcceptanceStore(database, transactions=transactions)
                with transactions.transaction() as scope:
                    event_id, grant = self.grant(
                        database, transactions, scope, other if mode == "wrong" else self.acceptance
                    )
                    if mode == "missing":
                        event_id = "00000000-0000-0000-0000-000000000000"
                    if mode == "revoked":
                        ScopedPermissionGrantService(
                            grants=SQLiteScopedPermissionGrantStore(database),
                            events=SQLiteEventStore(database),
                            transactions=transactions,
                        ).revoke_in_current_transaction(
                            scope=scope, **asdict(grant), actor_id="local.node.operator"
                        )
                    with self.assertRaises(RecipientAcceptancePersistenceError):
                        store.accept(
                            scope=scope,
                            expected=None,
                            replacement=self.acceptance,
                            presenter_origin="web_shell",
                            presenter_decision_proof_digest=DIGEST,
                            catalog_grant_event_id=event_id,
                        )
                self.assertIsNone(self.read())

    def test_foreign_or_retired_transaction_scopes_cannot_write(self):
        with closing(connect_existing_database(self.path)) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRecipientAcceptanceStore(database, transactions=transactions)
            with self.assertRaises(TransactionScopeError):
                store.invalidate(scope=None, expected=self.acceptance)
            with transactions.transaction() as scope:
                pass
            with self.assertRaises(TransactionScopeError):
                store.invalidate(scope=scope, expected=self.acceptance)

    def test_projection_rebuild_retains_invalidation_and_creates_no_new_events_or_grants(self):
        self.accept()
        invalidated = self.invalidate()
        before = last_event_sequence(self.home)
        with closing(connect_existing_database(self.path)) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRecipientAcceptanceStore(database, transactions=transactions)
            with transactions.transaction():
                database.execute(
                    "DELETE FROM relations WHERE id = ?", (self.acceptance.relation_id,)
                )
            with self.assertRaises(RecipientAcceptancePersistenceError):
                store.get(self.acceptance.payload["acceptance_id"])
            with transactions.transaction() as scope:
                self.assertEqual(
                    store.rebuild(
                        scope=scope, acceptance_id=self.acceptance.payload["acceptance_id"]
                    ),
                    invalidated,
                )
            with self.assertRaises(RecipientAcceptanceConflict):
                store.require_current(self.acceptance)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertEqual(self.read(), invalidated)

    def test_forged_predecessor_and_causal_grant_history_are_rejected(self):
        self.accept()
        before = last_event_sequence(self.home)
        with self.assertRaises(RecipientAcceptanceConflict):
            self.accept()
        self.assertEqual(last_event_sequence(self.home), before)
        with closing(connect_existing_database(self.path)) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRecipientAcceptanceStore(database, transactions=transactions)
            relation = SQLiteRelationStore(database).get_relation(self.acceptance.relation_id)
            event = SQLiteEventStore(database).get_event(relation.source_event_id)
            with transactions.transaction():
                # Deliberately append a forged successor; keep the actual
                # append-only ledger triggers enabled in this fixture.
                SQLiteEventStore(database).append(
                    event_type=RECIPIENT_ACCEPTANCE_EVENTS[0],
                    source=event.source,
                    actor_id=event.actor_id,
                    payload=recipient_accepted_event(
                        self.acceptance,
                        self.current_record(revision=2),
                        presenter_origin="cli_tty",
                        presenter_decision_proof_digest=DIGEST,
                        catalog_grant_event_id=self.acceptance.payload["connection_event_id"],
                    ),
                )
            with self.assertRaises(RecipientAcceptancePersistenceError):
                store.get(self.acceptance.payload["acceptance_id"])

    def test_catalog_reservation_and_marker_require_current_acceptance_and_reflection_fences_atomically(
        self,
    ):
        with closing(connect_existing_database(self.path)) as database:
            transactions = SQLiteUnitOfWork(database)
            recipients = SQLiteRecipientAcceptanceStore(database, transactions=transactions)
            catalogs = SQLiteCatalogOperationStore(database, transactions=transactions)
            with transactions.transaction() as scope:
                event_id, grant = self.grant(database, transactions, scope, self.acceptance)
                grant_event = SQLiteEventStore(database).get_event(event_id)
                record = CatalogOperationRecord(
                    record_payload("static_bearer")
                    | {
                        "operation_id": str(uuid4()),
                        "nonce": str(uuid4()),
                        "connection_id": self.connection.connection_id,
                        "connection_revision": self.acceptance.payload["connection_revision"],
                        "authority_scope": grant_event.payload["authority_scope"],
                        "grant_event_revision": grant_event.sequence,
                    }
                )
                with self.assertRaises(CatalogPersistenceUnavailable):
                    catalogs.reserve(scope=scope, record=record)
                recipients.accept(
                    scope=scope,
                    expected=None,
                    replacement=self.acceptance,
                    presenter_origin="cli_tty",
                    presenter_decision_proof_digest=DIGEST,
                    catalog_grant_event_id=event_id,
                )
                reserved = catalogs.reserve(scope=scope, record=record)
            with transactions.transaction() as scope:
                dispatched = catalogs.mark_dispatch_started(
                    scope=scope, expected=reserved, dispatched_at_epoch_ms=1_000_001
                )
            before = last_event_sequence(self.home)
            with (
                self.assertRaisesRegex(RuntimeError, "fixture reject failed"),
                transactions.transaction() as scope,
            ):
                recipients.invalidate(scope=scope, expected=self.acceptance)
                with patch.object(
                    catalogs, "_append", side_effect=RuntimeError("fixture reject failed")
                ):
                    catalogs.reject(
                        scope=scope,
                        expected=dispatched,
                        diagnostic_code="credential_reflection_blocked",
                    )
            self.assertEqual(last_event_sequence(self.home), before)
            self.assertEqual(recipients.require_current(self.acceptance), self.acceptance)
            self.assertEqual(catalogs.get(record.payload["operation_id"]), dispatched)
            with transactions.transaction() as scope:
                recipients.invalidate(scope=scope, expected=self.acceptance)
                rejected = catalogs.reject(
                    scope=scope,
                    expected=dispatched,
                    diagnostic_code="credential_reflection_blocked",
                )
            self.assertEqual(last_event_sequence(self.home), before + 2)
            self.assertEqual(rejected.state, "rejected")
            self.assertEqual(
                rejected.terminal_fact["diagnostic_code"], "credential_reflection_blocked"
            )
            self.assertTrue(rejected.dispatched)
            with (
                transactions.transaction() as scope,
                self.assertRaises(CatalogPersistenceUnavailable),
            ):
                catalogs.reserve(
                    scope=scope,
                    record=CatalogOperationRecord(
                        dict(record.payload, operation_id=str(uuid4()), nonce=str(uuid4()))
                    ),
                )
            self.assertEqual(
                recipients.get(self.acceptance.payload["acceptance_id"]).payload["state"],
                "invalidated",
            )

    def test_reflection_invalidation_quarantines_existing_catalog_observation_without_erasing_history(
        self,
    ):
        self.accept()
        with closing(connect_existing_database(self.path)) as database:
            transactions = SQLiteUnitOfWork(database)
            catalogs = SQLiteCatalogOperationStore(database, transactions=transactions)
            events = SQLiteEventStore(database)
            relation = SQLiteRelationStore(database).get_relation(self.acceptance.relation_id)
            acceptance_event = events.get_event(relation.source_event_id)
            grant_event = events.get_event(acceptance_event.payload["catalog_grant_event_id"])
            record = CatalogOperationRecord(
                record_payload("static_bearer")
                | {
                    "operation_id": str(uuid4()),
                    "nonce": str(uuid4()),
                    "connection_id": self.connection.connection_id,
                    "connection_revision": self.acceptance.payload["connection_revision"],
                    "authority_scope": grant_event.payload["authority_scope"],
                    "grant_event_revision": grant_event.sequence,
                }
            )
            with transactions.transaction() as scope:
                reserved = catalogs.reserve(scope=scope, record=record)
                dispatched = catalogs.mark_dispatch_started(
                    scope=scope, expected=reserved, dispatched_at_epoch_ms=1_000_001
                )
                observed = catalogs.observe(
                    scope=scope,
                    expected=dispatched,
                    response=McpCatalogReadResponse(catalog()),
                    observed_at_epoch_ms=1_000_002,
                    response_admission_digest=DIGEST,
                )
            revision = catalogs.require_observation_current(observed)
            self.assertEqual(catalogs.observation_at(revision), observed)
            self.invalidate()
            self.assertEqual(catalogs.get(record.payload["operation_id"]), observed)
            with self.assertRaises(CatalogPersistenceUnavailable):
                catalogs.require_observation_current(observed)
            with self.assertRaises(CatalogPersistenceUnavailable):
                catalogs.observation_at(revision)
