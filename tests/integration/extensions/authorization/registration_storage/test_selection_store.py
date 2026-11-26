"""Selection history, transaction custody and repair through each selected adapter.

The permissive admission seam here isolates persistence. Public command admission
is exercised separately in test_selections and test_typed_selections.
"""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.ports.external_authorizations.selections import (
    RegistrationSelectionConflict,
    RegistrationSelectionUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistrationSelection,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    SELECTION_EVENTS,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    REVIEW,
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

    def test_phase_source_facts_are_detached_and_changed_graph_is_rechecked(self):
        commands, query, arguments = self.custom()
        with patch(REVIEW, return_value=True):
            registration = commands.register_from_controlling_terminal(**arguments)
        selected = self.select(query=query)
        registration_id = registration.payload["registration_id"]
        selection_id = selected.payload["selection_id"]
        source_id = query["source_id"]

        def read(session):
            return (
                session.remote_sources.get(source_id),
                session.connections.get_active_with_event_revision(self.connection.connection_id),
                session.registration_store(
                    require_origin_current=self.deny_admission
                ).get_registration(registration_id),
                self.inspect(session).get_selection(selection_id),
            )

        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            expected = read(session)
            returned = read(session)
            self.assertEqual(returned, expected)
            object.__setattr__(returned[0], "revision", 999)
            object.__setattr__(returned[1][0], "display_name", "changed by reader")
            self.assertEqual(read(session), expected)
            # An externally substituted reader cannot consume the native
            # memo, even when an identical factory already populated it.
            store = self.inspect(session)
            with (
                patch.object(store, "_read_selection", side_effect=RuntimeError("replacement")),
                self.assertRaisesRegex(RuntimeError, "replacement"),
            ):
                store.get_selection(selection_id)

        with self.provider.session() as session, session.transaction():
            self.fixture_execute(
                session,
                "DELETE FROM relations WHERE relation_type="
                "'connection.authorization.oauth.client_registration_selection.registration.v1'",
            )
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
            self.assertRaises(RegistrationSelectionUnavailable),
        ):
            read(session)

    def test_writer_phase_does_not_reuse_selection_after_graph_mutation(self):
        selected = self.select()
        with self.provider.phase_session() as owner, owner.transaction() as (session, _):
            store = self.inspect(session)
            self.assertEqual(store.get_selection(selected.payload["selection_id"]), selected)
            self.fixture_execute(
                session,
                "DELETE FROM relations WHERE relation_type="
                "'connection.authorization.oauth.client_registration_selection.registration.v1'",
            )
            with self.assertRaises(RegistrationSelectionUnavailable):
                store.get_selection(selected.payload["selection_id"])

    def test_replacement_clear_and_historical_replay_preserve_empty_slot_and_ancestry(self):
        first = self.select()
        second = self.select()
        with self.provider.session() as session, session.transaction() as scope:
            store = self.inspect(session)
            predecessor = store.get_slot(first.payload["slot_digest"])
            empty = store.clear(scope=scope, expected=predecessor)
            self.assertEqual(empty.revision, 3)
            self.assertIsNone(empty.current)
        self.assertEqual(
            self.publish(
                first, ExternalRegistrationSlot(empty.slot_digest), admit=self.deny_admission
            ),
            first,
        )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            store = self.inspect(session)
            self.assertIsNone(store.get_current(empty.slot_digest))
            self.assertEqual(store.get_slot(empty.slot_digest), empty)
            for record in (first, second):
                self.assertEqual(store.get_selection(record.payload["selection_id"]), record)
        with self.assertRaises(RegistrationSelectionConflict):
            candidate = OAuthClientRegistrationSelection(
                dict(first.payload)
                | {"selection_id": str(uuid4()), "revision": predecessor.revision + 1}
            )
            self.publish(candidate, predecessor)
        self.assertEqual(len(self.facts()), 3)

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

    def test_graph_failure_rolls_back_only_this_mutation_when_outer_writer_catches_it(self):
        first = self.select()
        predecessor, candidate = self.next_record(first)
        with self.provider.session() as session, session.transaction() as scope:
            store = session.registration_selection_store(require_choice_current=lambda *_: None)
            with (
                patch.object(store._branes, "create_brane", side_effect=RuntimeError("synthetic")),
                self.assertRaises(RegistrationSelectionUnavailable),
            ):
                store.publish(scope=scope, expected=predecessor, selection=candidate)
            session.events.append(
                event_type="fixture.selection_survived", source="fixture", actor_id=None, payload={}
            )
        self.assertEqual(len(self.facts()), 1)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                self.inspect(session).get_selection(candidate.payload["selection_id"])
            )
            self.assertIsNone(session.branes.get_brane(candidate.payload["selection_id"]))
            self.assertEqual(
                len(
                    session.events.list_events_by_type(event_types=("fixture.selection_survived",))
                ),
                1,
            )

    def test_foreign_forged_expired_and_readonly_scopes_cannot_publish(self):
        first = self.select()
        predecessor, candidate = self.next_record(first)
        args = dict(expected=predecessor, selection=candidate)
        with self.provider.session() as writer:
            store = self.inspect(writer)
            with writer.transaction() as scope:
                for invalid in (None, TransactionScope()):
                    with self.assertRaises(TransactionScopeError):
                        store.publish(scope=invalid, **args)
                with (
                    self.provider.session(readonly=True) as foreign,
                    foreign.read_snapshot(),
                    self.assertRaises(TransactionScopeError),
                ):
                    self.inspect(foreign).publish(scope=scope, **args)
            with self.assertRaises(TransactionScopeError):
                store.publish(scope=scope, **args)
            with writer.read_snapshot(), self.assertRaises(TransactionScopeError):
                store.publish(scope=TransactionScope(), **args)
        self.assertEqual(len(self.facts()), 1)


class SQLiteSelectionStoreTests(SelectionStoreContract, unittest.TestCase):
    def test_standalone_registration_and_selection_reads_close_owned_native_snapshots(self):
        selected = self.select()
        with self.provider.session(readonly=True) as session:
            self.assertFalse(session._connection.in_transaction)
            registration = session.registration_store(require_origin_current=self.deny_admission)
            record = registration.get_registration(selected.payload["registration_id"])
            self.assertEqual(record.payload["registration_id"], selected.payload["registration_id"])
            self.assertFalse(session._connection.in_transaction)
            self.assertEqual(
                self.inspect(session).get_current(selected.payload["slot_digest"]), selected
            )
            self.assertFalse(session._connection.in_transaction)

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
