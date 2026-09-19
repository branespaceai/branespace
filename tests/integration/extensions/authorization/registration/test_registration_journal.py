"""Real SQLite registration journal; trusted source/terminal admission is fixture supplied."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.connections.oauth_registrations import (
    RegistrationPersistenceUnavailable,
    RegistrationPublicationConflict,
    SQLiteAuthorizationRegistrationStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
    OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
    OAuthClientRegistration,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    REGISTRATION_EVENT_SOURCE,
    REGISTRATION_EVENTS,
    REGISTRATION_PUBLISHED_EVENT,
    publication_event,
)
from tests.contract.authorization.registrations.test_client_registrations import (
    operator_origin,
    registration_payload,
)


class _LostCommitConnection(sqlite3.Connection):
    lose_commit = False

    def execute(self, sql, parameters=()):
        result = super().execute(sql, parameters)
        if sql == "COMMIT" and self.lose_commit:
            self.lose_commit = False
            raise sqlite3.OperationalError("synthetic_lost_commit_acknowledgement")
        return result


class OAuthRegistrationJournalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="branespace-registration-journal-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name).resolve()
        cls.base = cls.root / "base"
        initialize_database(cls.base)

    def setUp(self):
        home = self.root / str(uuid.uuid4())
        home.mkdir()
        self.path = database_path(home)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(database_path(self.base), self.path)
        self.database = connect_existing_database(self.path)
        self.addCleanup(self.database.close)
        self.transactions = SQLiteUnitOfWork(self.database)
        self.admissions = []
        self.store = self.make_store(self.database, self.transactions)

    def make_store(self, database, transactions, *, admit=None):
        def current(registration, scope):
            transactions.require_active_for_connection(scope, connection=database)
            self.admissions.append(registration.payload["registration_id"])
            if admit is not None:
                return admit(registration)

        return SQLiteAuthorizationRegistrationStore(
            database, transactions=transactions, require_origin_current=current
        )

    def record(self, *, origin=None, registration_id=None):
        origin = operator_origin() if origin is None else origin
        if (
            origin["origin_class"] == "local_operator"
            and SQLiteBraneStore(self.database).get_brane(origin["remote_source_brane_id"]) is None
        ):
            with self.transactions.transaction():
                event = SQLiteEventStore(self.database).append(
                    event_type="fixture.source.created",
                    source="fixture",
                    actor_id="local.node.operator",
                    payload={"source_id": origin["remote_source_brane_id"]},
                )
                SQLiteBraneStore(self.database).create_brane(
                    brane_id=origin["remote_source_brane_id"],
                    brane_type="agent.tool.remote_source.custom.v1",
                    source_event_id=event.id,
                )
        return OAuthClientRegistration(
            registration_payload(origin, registration_id=registration_id)
        )

    def publish(self, saved, expected=None, *, store=None, transactions=None):
        store = self.store if store is None else store
        transactions = self.transactions if transactions is None else transactions
        expected = (
            ExternalRegistrationSlot(saved.payload["slot_digest"]) if expected is None else expected
        )
        with transactions.transaction() as scope:
            return store.publish(
                scope=scope, expected=expected, registration=saved, actor_id="local.node.operator"
            )

    def event_count(self):
        return self.database.execute(
            "SELECT count(*) FROM events WHERE event_type IN (?, ?)", REGISTRATION_EVENTS
        ).fetchone()[0]

    def test_publication_creates_the_canonical_brane_relation_and_survives_reopen(self):
        saved = self.record()
        self.assertEqual(self.publish(saved), saved)
        self.assertEqual(self.store.get_current(saved.payload["slot_digest"]), saved)
        brane = SQLiteBraneStore(self.database).get_brane(saved.payload["registration_id"])
        self.assertEqual(brane.brane_type, OAUTH_CLIENT_REGISTRATION_SCHEMA_ID)
        relation_id = str(
            uuid.uuid5(uuid.UUID(brane.id), OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION)
        )
        relation = SQLiteRelationStore(self.database).get_relation(relation_id)
        self.assertEqual(
            [item.target_id for item in relation.participants],
            [brane.id, saved.payload["origin"]["remote_source_brane_id"]],
        )
        with closing(connect_existing_database(self.path)) as reopened:
            store = self.make_store(
                reopened,
                SQLiteUnitOfWork(reopened),
                admit=lambda _: self.fail("read must not reauthorize"),
            )
            self.assertEqual(store.get_registration(brane.id), saved)
            self.assertEqual(store.get_slot(saved.payload["slot_digest"]).revision, 1)
        self.assertEqual(self.admissions, [brane.id])

    def test_one_replacement_event_preserves_history_and_stale_cas_appends_nothing(self):
        first = self.record()
        self.publish(first)
        expected = self.store.get_slot(first.payload["slot_digest"])
        second = self.record(origin=dict(first.payload["origin"], source_revision=2))
        self.publish(second, expected)
        self.assertEqual(self.event_count(), 2)
        self.assertEqual(self.store.get_current(expected.slot_digest), second)
        self.assertEqual(self.store.get_registration(first.payload["registration_id"]), first)
        stale = self.record(origin=dict(first.payload["origin"], source_revision=3))
        with self.assertRaises(RegistrationPublicationConflict):
            self.publish(stale, expected)
        self.assertEqual(self.event_count(), 2)
        # An identical old command returns its historical metadata, without
        # changing currentness or calling source admission a second time.
        self.publish(first)
        self.assertEqual(self.store.get_current(expected.slot_digest), second)
        self.assertEqual(len(self.admissions), 2)
        self.assertEqual(self.event_count(), 2)

    def test_retirement_and_restart_do_not_reset_an_empty_slot_revision(self):
        saved = self.record()
        self.publish(saved)
        current = self.store.get_slot(saved.payload["slot_digest"])
        with self.transactions.transaction() as scope:
            retired = self.store.retire(
                scope=scope, expected=current, actor_id="local.node.operator"
            )
        self.assertEqual((retired.revision, retired.current), (2, None))
        self.publish(saved)
        self.assertIsNone(self.store.get_current(current.slot_digest))
        replacement = self.record(origin=saved.payload["origin"])
        with self.assertRaises(RegistrationPublicationConflict):
            self.publish(replacement)
        self.publish(replacement, retired)
        self.assertEqual(self.store.get_slot(current.slot_digest).revision, 3)
        self.assertEqual(self.event_count(), 3)

    def test_missing_projections_fail_closed_and_rebuild_from_complete_events(self):
        saved = self.record()
        self.publish(saved)
        relation_id = str(
            uuid.uuid5(
                uuid.UUID(saved.payload["registration_id"]),
                OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
            )
        )
        self.database.execute("DELETE FROM external_authorization_registration_slots")
        self.database.execute("DELETE FROM relations WHERE id = ?", (relation_id,))
        self.database.execute(
            "DELETE FROM branes WHERE id = ?", (saved.payload["registration_id"],)
        )
        with self.assertRaises(RegistrationPersistenceUnavailable):
            self.store.get_current(saved.payload["slot_digest"])
        with self.transactions.transaction() as scope:
            self.store.rebuild(scope=scope, slot_digest=saved.payload["slot_digest"])
        self.assertEqual(self.store.get_current(saved.payload["slot_digest"]), saved)
        self.assertEqual(self.event_count(), 1)
        self.assertEqual(len(self.admissions), 1)

    def test_tampered_pointer_and_adjacency_cannot_vouch_for_a_current_registration(self):
        saved = self.record()
        self.publish(saved)
        self.database.execute(
            "UPDATE external_authorization_registration_slots SET record_digest = ?",
            ("sha256:" + "0" * 64,),
        )
        with self.assertRaises(RegistrationPersistenceUnavailable):
            self.store.get_current(saved.payload["slot_digest"])
        with self.transactions.transaction() as scope:
            self.store.rebuild(scope=scope, slot_digest=saved.payload["slot_digest"])
        self.database.execute("DELETE FROM relation_adjacency")
        with self.assertRaises(RegistrationPersistenceUnavailable):
            self.store.get_current(saved.payload["slot_digest"])
        with self.transactions.transaction() as scope:
            self.store.rebuild(scope=scope, slot_digest=saved.payload["slot_digest"])
        self.assertEqual(self.store.get_current(saved.payload["slot_digest"]), saved)

    def test_participant_failure_rolls_back_every_registration_write_even_if_caught(self):
        saved = self.record()
        with self.transactions.transaction() as scope:
            with (
                patch.object(
                    self.store,
                    "_write_pointer",
                    side_effect=RuntimeError("synthetic-private-diagnostic"),
                ),
                self.assertRaisesRegex(
                    RegistrationPersistenceUnavailable, "^registration_persistence_unavailable$"
                ),
            ):
                self.store.publish(
                    scope=scope,
                    expected=ExternalRegistrationSlot(saved.payload["slot_digest"]),
                    registration=saved,
                    actor_id="local.node.operator",
                )
            self.assertEqual(self.event_count(), 0)
            self.assertIsNone(
                SQLiteBraneStore(self.database).get_brane(saved.payload["registration_id"])
            )
        self.assertEqual(self.store.get_slot(saved.payload["slot_digest"]).revision, 0)

    def test_origin_denial_wrong_actor_and_foreign_transaction_scope_cannot_publish(self):
        saved = self.record()
        denied = self.make_store(self.database, self.transactions, admit=lambda _: False)
        with self.assertRaises(RegistrationPublicationConflict):
            self.publish(saved, store=denied)
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(RegistrationPublicationConflict),
        ):
            self.store.publish(
                scope=scope,
                expected=ExternalRegistrationSlot(saved.payload["slot_digest"]),
                registration=saved,
                actor_id="fixture.plugin",
            )
        with (
            SQLiteUnitOfWork(self.database).transaction() as wrong_scope,
            self.assertRaises(TransactionScopeError),
        ):
            self.store.publish(
                scope=wrong_scope,
                expected=ExternalRegistrationSlot(saved.payload["slot_digest"]),
                registration=saved,
                actor_id="local.node.operator",
            )
        self.assertEqual(self.event_count(), 0)

    def test_global_registration_identity_cannot_be_reused_in_another_slot(self):
        saved = self.record()
        self.publish(saved)
        other = self.record(registration_id=saved.payload["registration_id"])
        with self.assertRaises(RegistrationPublicationConflict):
            self.publish(other)
        self.assertEqual(self.event_count(), 1)
        # Corrupt canonical history is rejected on replay as well as append.
        with self.transactions.transaction():
            SQLiteEventStore(self.database).append(
                event_type=REGISTRATION_PUBLISHED_EVENT,
                source=REGISTRATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=publication_event(
                    ExternalRegistrationSlot(other.payload["slot_digest"]), other
                ),
            )
        for slot in (saved.payload["slot_digest"], other.payload["slot_digest"]):
            with self.assertRaises(RegistrationPersistenceUnavailable):
                self.store.get_slot(slot)

    def test_lost_commit_acknowledgement_is_inspectable_and_identical_replay_adds_no_event(self):
        saved = self.record()
        with closing(
            sqlite3.connect(self.path, isolation_level=None, factory=_LostCommitConnection)
        ) as faulted:
            faulted.row_factory = sqlite3.Row
            faulted.execute("PRAGMA foreign_keys = ON")
            transactions = SQLiteUnitOfWork(faulted)
            store = self.make_store(faulted, transactions)
            faulted.lose_commit = True
            with self.assertRaises(TransactionCommitOutcomeUnknownError):
                self.publish(saved, store=store, transactions=transactions)
        self.assertEqual(self.store.get_current(saved.payload["slot_digest"]), saved)
        self.assertEqual(self.event_count(), 1)
        self.publish(saved)
        self.assertEqual(self.event_count(), 1)
        self.assertEqual(len(self.admissions), 1)
