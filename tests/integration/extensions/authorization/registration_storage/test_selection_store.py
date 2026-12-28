"""Selection history, transaction custody and repair through each selected adapter.

The permissive admission seam here isolates persistence. Public command admission
is exercised separately in test_selections and test_typed_selections.
"""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

from branespace.kernel.ports.external_authorizations.selections import (
    RegistrationSelectionConflict,
    RegistrationSelectionUnavailable,
)
from branespace.kernel.services.connections.oauth._journals.selection_events import (
    SELECTION_EVENTS,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistrationSelection,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)


class SelectionStoreContract(SelectionFixture):
    @staticmethod
    def fixture_execute(session, statement):
        return session._connection.execute(statement)

    def inspect(self, session):
        return session.registration_selection_store(require_choice_current=self.deny_admission)

    def facts(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=SELECTION_EVENTS)

    def next_record(self, saved):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            predecessor = self.inspect(session).get_slot(saved.payload["slot_digest"])
        candidate = OAuthClientRegistrationSelection(
            dict(saved.payload)
            | {"selection_id": str(uuid4()), "revision": predecessor.revision + 1}
        )
        return predecessor, candidate

    def publish(self, candidate, predecessor, *, admit=None):
        with self.provider.session() as session, session.transaction() as scope:
            store = session.registration_selection_store(
                require_choice_current=(lambda *_: None) if admit is None else admit
            )
            return store.publish(scope=scope, expected=predecessor, selection=candidate)

    def test_two_writers_from_one_predecessor_have_one_winner(self):
        first = self.select()
        predecessor, candidate = self.next_record(first)
        other = OAuthClientRegistrationSelection(
            dict(candidate.payload) | {"selection_id": str(uuid4())}
        )
        barrier = Barrier(2)

        def compete(record):
            barrier.wait(5)
            try:
                return self.publish(record, predecessor)
            except RegistrationSelectionConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            winners = tuple(r for r in workers.map(compete, (candidate, other)) if r is not None)
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(self.facts()), 2)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(self.inspect(session).get_current(predecessor.slot_digest), winners[0])

    def test_reader_keeps_one_history_while_another_writer_replaces_choice(self):
        first = self.select()
        predecessor, candidate = self.next_record(first)
        written = Event()

        def publish():
            with self.provider.session() as session, session.transaction() as scope:
                session.registration_selection_store(
                    require_choice_current=lambda *_: None
                ).publish(scope=scope, expected=predecessor, selection=candidate)
                written.set()

        with ThreadPoolExecutor(max_workers=1) as worker:
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                store = self.inspect(session)
                self.assertEqual(store.get_current(predecessor.slot_digest), first)
                future = worker.submit(publish)
                self.assertTrue(written.wait(5))
                self.assertEqual(store.get_slot(predecessor.slot_digest), predecessor)
                self.assertIsNone(store.get_selection(candidate.payload["selection_id"]))
            future.result(timeout=6)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(self.inspect(session).get_current(predecessor.slot_digest), candidate)

    def test_missing_relation_fails_closed_and_rebuild_has_no_admission_or_new_fact(self):
        first = self.select()
        with self.provider.session() as session:
            with session.transaction():
                self.fixture_execute(
                    session,
                    "DELETE FROM relations WHERE relation_type="
                    "'connection.authorization.oauth.client_registration_selection.registration.v1'",
                )
            store = self.inspect(session)
            with self.assertRaises(RegistrationSelectionUnavailable):
                store.get_selection(first.payload["selection_id"])
            with session.transaction() as scope:
                store.rebuild(scope=scope, slot_digest=first.payload["slot_digest"])
            self.assertEqual(store.get_current(first.payload["slot_digest"]), first)
        self.assertEqual(len(self.facts()), 1)


class SQLiteSelectionStoreTests(SelectionStoreContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen

    def test_existing_history_migrates_selected_and_cleared_slots_without_new_events(self):
        import sqlite3

        from branespace.data_layer.sqlite.database.manager import load_migrations, run_migrations
        from branespace.data_layer.sqlite.governance.connections.oauth_registration_selections import (
            SQLiteAuthorizationRegistrationSelectionStore,
        )
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        first, second = self.select(), self.select()
        for cleared in (False, True):
            with self.subTest(cleared=cleared):
                if cleared:
                    with self.provider.session() as session, session.transaction() as scope:
                        store = self.inspect(session)
                        store.clear(
                            scope=scope, expected=store.get_slot(first.payload["slot_digest"])
                        )
                with self.provider.session(readonly=True) as session, session.read_snapshot():
                    expected = self.inspect(session).get_slot(first.payload["slot_digest"])
                    database = sqlite3.connect(":memory:", isolation_level=None)
                    self.addCleanup(database.close)
                    database.row_factory = sqlite3.Row
                    session._connection.backup(database)

                # Recreate the preceding schema on a disposable copy. Canonical
                # events and their graph stay byte-for-byte unchanged; only the
                # two new migrations' derived objects and receipts are removed.
                database.execute("DROP TABLE oauth_recipient_rejections")
                database.execute("DROP TABLE external_authorization_registration_selection_slots")
                for name in (
                    "oauth_slot_head_idx",
                    "oauth_registration_lookup_idx",
                    "oauth_selection_lookup_idx",
                    "oauth_source_head_idx",
                    "oauth_connection_head_idx",
                    "remote_source_connection_creation_idx",
                    "oauth_resource_lookup_idx",
                ):
                    database.execute(f'DROP INDEX "{name}"')
                for name in (
                    "oauth_slot_digest",
                    "oauth_registration_id",
                    "oauth_selection_id",
                    "remote_source_id",
                    "oauth_connection_id",
                    "oauth_resource_identity",
                ):
                    database.execute(f'ALTER TABLE events DROP COLUMN "{name}"')
                database.execute("DELETE FROM kernel_migrations WHERE version IN ('0014','0015')")
                before = tuple(
                    tuple(row)
                    for row in database.execute(
                        "SELECT sequence,id,event_type,actor_id,source,payload_json,created_at "
                        "FROM events"
                    )
                )

                migrations = load_migrations()
                self.assertEqual(run_migrations(database, migrations), 2)
                self.assertEqual(run_migrations(database, migrations), 0)
                after = tuple(
                    tuple(row)
                    for row in database.execute(
                        "SELECT sequence,id,event_type,actor_id,source,payload_json,created_at "
                        "FROM events"
                    )
                )
                self.assertEqual(after, before)
                current = SQLiteAuthorizationRegistrationSelectionStore(
                    database,
                    transactions=SQLiteUnitOfWork(database),
                    require_choice_current=self.deny_admission,
                )
                self.assertEqual(current.get_slot(expected.slot_digest), expected)
                self.assertEqual(
                    current.get_current(expected.slot_digest), None if cleared else second
                )
                self.assertEqual(current.get_selection(first.payload["selection_id"]), first)
                self.assertEqual(current.audit(expected.slot_digest), expected)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectionStoreTests(SelectionStoreContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
