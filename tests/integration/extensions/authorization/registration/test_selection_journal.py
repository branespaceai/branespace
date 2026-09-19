"""Canonical selection history, exact parent joins, repair and transaction faults."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.connections.oauth_registration_selections import (
    RegistrationSelectionConflict,
    RegistrationSelectionUnavailable,
    SQLiteAuthorizationRegistrationSelectionStore,
)
from branespace.data_layer.sqlite.governance.connections.oauth_registrations import (
    SQLiteAuthorizationRegistrationStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_sources import (
    SQLiteRemoteSourceStore,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    ConnectionOrigin,
    connection_binding_digest,
    connection_created_payload,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
    OAuthClientRegistration,
    OAuthClientRegistrationSelection,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    SELECTION_EVENT_SOURCE,
    SELECTION_EVENTS,
    selection_event,
)
from tests.contract.authorization.registrations.test_client_registrations import (
    registration_payload,
)
from tests.contract.authorization.registrations.test_registration_selections import (
    oauth_source,
    selection_payload,
)

from .test_registration_journal import (
    _LostCommitConnection,
)


class RegistrationSelectionJournalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="branespace-selection-journal-")
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name).resolve()
        cls.base = cls.root / "base"
        initialize_database(cls.base)

    def setUp(self):
        home = self.root / str(uuid4())
        self.path = database_path(home)
        self.path.parent.mkdir(parents=True)
        shutil.copyfile(database_path(self.base), self.path)
        self.database = connect_existing_database(self.path)
        self.addCleanup(self.database.close)
        self.transactions = SQLiteUnitOfWork(self.database)
        self.events = SQLiteEventStore(self.database)
        source = oauth_source()
        fields = {
            "connection_id": source.connection_id,
            "display_name": "Disposable connection",
            "connection_type_id": source.content.payload["connection_type_id"],
            "declaring_plugin_id": "ai.fixture.connection",
            "connection_type_digest": source.content.payload["connection_type_declaration_digest"],
            "settings": {"endpoint": "https://resource.example/workspace"},
            "secret_refs": {},
        }
        with self.transactions.transaction() as scope:
            self.connection = SQLiteConnectionStore(self.database).create(**fields)
            event = self.events.append(
                event_type=CONNECTION_CREATED_EVENT_TYPE,
                source=CONNECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=connection_created_payload(
                    **fields, origin=ConnectionOrigin("cli", "trusted_local_command")
                ),
            )
            self.connection_revision = event.sequence
            self.source = replace(source, connection_created_event_id=event.id)
            self.sources = SQLiteRemoteSourceStore(self.database, transactions=self.transactions)
            self.sources.create(scope=scope, source=self.source)
        self.registrations = SQLiteAuthorizationRegistrationStore(
            self.database, transactions=self.transactions, require_origin_current=lambda *_: None
        )
        origin = {
            "origin_class": "local_operator",
            "remote_source_brane_id": self.source.source_brane_id,
            "source_revision": self.source.revision,
            "source_content_digest": self.source.content.digest,
            "source_relation_digest": self.source.relation_digest,
            "command_operation_id": str(uuid4()),
        }
        self.registration = OAuthClientRegistration(
            registration_payload(origin)
            | {
                name: self.source.content.payload[name]
                for name in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                    "endpoint_setting_field",
                )
            }
        )
        with self.transactions.transaction() as scope:
            self.registrations.publish(
                scope=scope,
                expected=ExternalRegistrationSlot(self.registration.payload["slot_digest"]),
                registration=self.registration,
                actor_id="local.node.operator",
            )
        self.admissions = []
        self.store = self.make_store(self.database, self.transactions)

    def make_store(self, database, transactions, admit=None):
        def current(selection, scope):
            transactions.require_active_for_connection(scope, connection=database)
            self.admissions.append(selection.payload["selection_id"])
            if admit is not None:
                return admit(selection)

        return SQLiteAuthorizationRegistrationSelectionStore(
            database, transactions=transactions, require_choice_current=current
        )

    def record(self, **changes):
        return OAuthClientRegistrationSelection(
            selection_payload(source=self.source)
            | {
                "connection_revision": self.connection_revision,
                "connection_binding_digest": connection_binding_digest(self.connection),
                "registration_id": self.registration.payload["registration_id"],
                "registration_record_digest": self.registration.digest,
            }
            | changes
        )

    def publish(self, record, expected=None):
        if expected is None:
            expected = ExternalRegistrationSlot(record.payload["slot_digest"])
        with self.transactions.transaction() as scope:
            return self.store.publish(scope=scope, expected=expected, selection=record)

    def count(self):
        return self.database.execute(
            "SELECT count(*) FROM events WHERE event_type IN (?, ?)", SELECTION_EVENTS
        ).fetchone()[0]

    def test_replacement_clear_restart_and_duplicate_preserve_history_without_revival(self):
        first = self.record()
        self.publish(first)
        one = self.store.get_slot(first.payload["slot_digest"])
        second = self.record(revision=2)
        self.publish(second, one)
        with self.transactions.transaction() as scope:
            empty = self.store.clear(scope=scope, expected=self.store.get_slot(one.slot_digest))
        self.assertEqual(empty.revision, 3)
        self.assertIsNone(empty.current)
        with closing(connect_existing_database(self.path)) as reopened:
            store = self.make_store(
                reopened,
                SQLiteUnitOfWork(reopened),
                admit=lambda _: self.fail("read invoked admission"),
            )
            self.assertEqual(store.get_selection(first.payload["selection_id"]), first)
            self.assertEqual(store.get_selection(second.payload["selection_id"]), second)
            self.assertIsNone(store.get_current(one.slot_digest))
        self.publish(first)
        self.assertEqual(len(self.admissions), 2)
        self.assertEqual(self.count(), 3)
        self.assertEqual(self.store.get_slot(one.slot_digest), empty)

    def test_exact_slot_cas_rejects_competing_and_empty_aba(self):
        first = self.record()
        self.publish(first)
        one = self.store.get_slot(first.payload["slot_digest"])
        with self.assertRaises(RegistrationSelectionConflict):
            self.publish(self.record())
        with self.transactions.transaction() as scope:
            self.store.clear(scope=scope, expected=one)
        with self.assertRaises(RegistrationSelectionConflict):
            self.publish(self.record())
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(RegistrationSelectionConflict),
        ):
            self.store.clear(scope=scope, expected=one)
        self.assertEqual(self.count(), 2)

    def test_foreign_scope_and_failed_admission_leave_no_fact_or_graph(self):
        selected = self.record()
        with (
            closing(connect_existing_database(self.path)) as other,
            SQLiteUnitOfWork(other).transaction() as wrong,
            self.assertRaises(TransactionScopeError),
        ):
            self.store.publish(
                scope=wrong,
                expected=ExternalRegistrationSlot(selected.payload["slot_digest"]),
                selection=selected,
            )
        store = self.make_store(self.database, self.transactions, admit=lambda _: True)
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(RegistrationSelectionConflict),
        ):
            store.publish(
                scope=scope,
                expected=ExternalRegistrationSlot(selected.payload["slot_digest"]),
                selection=selected,
            )
        self.assertEqual(self.count(), 0)
        self.assertIsNone(
            SQLiteBraneStore(self.database).get_brane(selected.payload["selection_id"])
        )

    def test_selected_registration_must_be_current_but_historical_selection_survives_retirement(
        self,
    ):
        selected = self.record()
        self.publish(selected)
        with self.transactions.transaction() as scope:
            self.registrations.retire(
                scope=scope,
                expected=self.registrations.get_slot(self.registration.payload["slot_digest"]),
                actor_id="local.node.operator",
            )
        self.assertEqual(self.store.get_selection(selected.payload["selection_id"]), selected)
        with self.assertRaises(RegistrationSelectionConflict):
            self.publish(
                self.record(revision=2), self.store.get_slot(selected.payload["slot_digest"])
            )
        self.assertEqual(self.count(), 1)

    def test_source_revision_drift_rejects_publication_and_retains_prior_history(self):
        selected = self.record()
        self.publish(selected)
        with self.transactions.transaction() as scope:
            self.sources.compare_and_set(
                scope=scope,
                expected=self.source,
                replacement=replace(self.source, revision=2, state="disabled"),
            )
        self.assertEqual(self.store.get_selection(selected.payload["selection_id"]), selected)
        with self.assertRaises(RegistrationSelectionUnavailable):
            self.publish(
                self.record(revision=2), self.store.get_slot(selected.payload["slot_digest"])
            )
        self.assertEqual(self.count(), 1)

    def test_digest_parent_and_connection_revision_mismatches_cannot_publish(self):
        for changes in (
            {"registration_record_digest": "sha256:" + "a" * 64},
            {"registration_id": str(uuid4())},
            {"connection_revision": self.connection_revision + 1},
            {"connection_binding_digest": "sha256:" + "b" * 64},
        ):
            with (
                self.subTest(fields=tuple(changes)),
                self.assertRaises(RegistrationSelectionConflict),
            ):
                self.publish(self.record(**changes))
        self.assertEqual(self.count(), 0)

    def test_projection_rebuild_repairs_missing_graph_without_admission_or_events(self):
        selected = self.record()
        self.publish(selected)
        relation_id = str(
            uuid5(
                UUID(selected.payload["selection_id"]), OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION
            )
        )
        with self.transactions.transaction():
            self.database.execute("DELETE FROM relations WHERE id = ?", (relation_id,))
            self.database.execute(
                "DELETE FROM branes WHERE id = ?", (selected.payload["selection_id"],)
            )
        with self.assertRaises(RegistrationSelectionUnavailable):
            self.store.get_selection(selected.payload["selection_id"])
        with self.transactions.transaction() as scope:
            self.store.rebuild(scope=scope, slot_digest=selected.payload["slot_digest"])
        self.assertEqual(self.store.get_selection(selected.payload["selection_id"]), selected)
        self.assertEqual(self.count(), 1)
        self.assertEqual(len(self.admissions), 1)
        with self.transactions.transaction():
            self.database.execute(
                "DELETE FROM relation_adjacency WHERE relation_id = ?", (relation_id,)
            )
        with self.assertRaises(RegistrationSelectionUnavailable):
            self.store.get_selection(selected.payload["selection_id"])
        with self.transactions.transaction() as scope:
            self.store.rebuild(scope=scope, slot_digest=selected.payload["slot_digest"])
        self.assertEqual(self.store.get_selection(selected.payload["selection_id"]), selected)

    def test_repair_never_overwrites_unrelated_brane_identity(self):
        selected = self.record()
        self.publish(selected)
        with self.transactions.transaction():
            self.database.execute(
                "UPDATE branes SET brane_type = 'fixture.unrelated' WHERE id = ?",
                (selected.payload["selection_id"],),
            )
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(RegistrationSelectionConflict),
        ):
            self.store.rebuild(scope=scope, slot_digest=selected.payload["slot_digest"])
        self.assertEqual(
            SQLiteBraneStore(self.database).get_brane(selected.payload["selection_id"]).brane_type,
            "fixture.unrelated",
        )
        self.assertEqual(self.count(), 1)

    def test_caught_graph_failure_rolls_back_the_whole_mutation(self):
        selected = self.record()
        with self.transactions.transaction() as scope:
            with (
                patch.object(
                    self.store._relations,
                    "create_relation",
                    side_effect=RuntimeError("synthetic graph failure"),
                ),
                self.assertRaises(RegistrationSelectionUnavailable),
            ):
                self.store.publish(
                    scope=scope,
                    expected=ExternalRegistrationSlot(selected.payload["slot_digest"]),
                    selection=selected,
                )
            self.assertEqual(self.count(), 0)
            self.assertIsNone(
                SQLiteBraneStore(self.database).get_brane(selected.payload["selection_id"])
            )
        self.assertEqual(self.count(), 0)

    def test_lost_commit_acknowledgement_remains_unknown_and_inspectable(self):
        import sqlite3

        selected = self.record()
        with closing(
            sqlite3.connect(self.path, isolation_level=None, factory=_LostCommitConnection)
        ) as database:
            database.row_factory = sqlite3.Row
            database.execute("PRAGMA foreign_keys = ON")
            transactions = SQLiteUnitOfWork(database)
            store = self.make_store(database, transactions)
            database.lose_commit = True
            with (
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                transactions.transaction() as scope,
            ):
                store.publish(
                    scope=scope,
                    expected=ExternalRegistrationSlot(selected.payload["slot_digest"]),
                    selection=selected,
                )
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.store.get_selection(selected.payload["selection_id"]), selected)

    def test_duplicate_publication_identity_is_rejected(self):
        selected = self.record()
        self.publish(selected)
        kind, payload = selection_event(
            ExternalRegistrationSlot(selected.payload["slot_digest"]), selected
        )
        with self.transactions.transaction():
            self.events.append(
                event_type=kind,
                source=SELECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
        with self.assertRaises(RegistrationSelectionUnavailable):
            self.store.get_selection(selected.payload["selection_id"])
