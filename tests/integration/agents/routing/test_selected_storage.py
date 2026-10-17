"""Canonical routing Profile commands through each native session contract."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier, Event
from unittest.mock import patch

from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    new_preset_id,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    RoutingProfileCandidate,
    RoutingProfileDocument,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.composition_presets.routing import (
    RoutingProfileCommands,
    RoutingProfileConflict,
)
from tests.integration.substrate.persistence import test_conversation_storage as native

TIME = "2026-10-09T12:00:00.000Z"


def document(label="Router"):
    return RoutingProfileDocument(
        label,
        "fixture.router",
        "fixture.router.plugin",
        "sha256:" + "1" * 64,
        "sha256:" + "2" * 64,
        None,
        (
            RoutingProfileCandidate(
                "basic",
                AGENT_RUN_COMPOSITION_PRESET_FAMILY,
                "preset_" + "3" * 32,
                "rev_" + "4" * 32,
                "Short answers",
            ),
        ),
        "basic",
    )


class RoutingStorageContract:
    def prepare_target(self):
        from tests.support.substrate.structured_content import create_managed_command

        with self.provider.session() as session, session.transaction() as scope:
            command = create_managed_command(session, scope)
        self._routing_candidate = (command.preset_id, command.preset_revision)

    def mutate(self, operation="create", *, record=None, value=None, session=None):
        if session is None:
            with self.provider.session() as session:
                return self.mutate(operation, record=record, value=value, session=session)
        value = document() if value is None and operation == "create" else value
        if value is not None and value.candidates[0].preset_id == "preset_" + "3" * 32:
            identity, revision = self._routing_candidate
            value = replace(
                value,
                candidates=(
                    replace(value.candidates[0], preset_id=identity, preset_revision=revision),
                ),
            )
        return RoutingProfileCommands(
            profiles=session.routing_profiles, events=session.events, transactions=session
        ).mutate(
            operation=operation,
            profile_id=new_preset_id() if record is None else record.profile_id,
            document=value,
            expected_revision=None if record is None else record.revision,
            timestamp=TIME,
            command_origin="local.cli",
            actor_id="local.node.operator",
        )

    def test_lifecycle_reopen_and_historical_receipts(self):
        created = self.mutate()
        changed = self.mutate("replace", record=created.record, value=document("Changed"))
        same = self.mutate("replace", record=changed.record, value=document("Changed"))
        self.assertFalse(same.changed)
        deleted = self.mutate("delete", record=changed.record)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            store = session.routing_profiles
            self.assertEqual(store.get(created.record.profile_id), deleted.record)
            self.assertEqual(store.list_records(limit=10, after_profile_id=None), ())
            self.assertEqual(
                store.list_records(limit=10, after_profile_id=None, include_deleted=True),
                (deleted.record,),
            )
            for mutation in (created, changed, deleted):
                self.assertEqual(store.record_at_event(mutation.event_id), mutation.record)
                self.assertEqual(
                    store.event_for_revision(mutation.record.profile_id, mutation.record.revision),
                    (mutation.event_id, mutation.event_sequence),
                )
            self.assertEqual(
                tuple(
                    event
                    for event in session.events.list_events()
                    if event.source == "kernel.permissions"
                ),
                (),
            )

    def test_failed_projection_rolls_back_event(self):
        with self.provider.session() as session:
            before = session.events.list_events()
            with (
                patch.object(session.routing_profiles, "save", side_effect=LookupError),
                self.assertRaises(LookupError),
            ):
                self.mutate(session=session)
            self.assertEqual(session.events.list_events(), before)
            self.assertEqual(
                session.routing_profiles.list_records(limit=10, after_profile_id=None), ()
            )

    def test_competing_replacements_commit_one_revision(self):
        created = self.mutate().record
        barrier = Barrier(2)

        def update(label):
            barrier.wait(timeout=10)
            try:
                return self.mutate("replace", record=created, value=document(label)).record
            except RoutingProfileConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = tuple(pool.map(update, ("one", "two")))
        self.assertEqual(sum(item is not None for item in results), 1)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIn(session.routing_profiles.get(created.profile_id), results)

    def test_deleted_records_do_not_truncate_keyset_pages(self):
        with self.provider.session() as session:
            records = sorted(
                (self.mutate(session=session).record for _ in range(103)),
                key=lambda record: record.profile_id,
            )
            for record in records[:102]:
                self.mutate("delete", record=record, session=session)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            store = session.routing_profiles
            self.assertEqual(store.list_records(limit=2, after_profile_id=None), (records[-1],))
            first = store.list_records(limit=101, after_profile_id=None, include_deleted=True)
            last = store.list_records(
                limit=101, after_profile_id=first[-1].profile_id, include_deleted=True
            )
            self.assertEqual(
                [record.profile_id for record in (*first, *last)],
                [record.profile_id for record in records],
            )
            for options in ({"limit": True}, {"limit": 0}, {"include_deleted": 1}):
                with self.assertRaises(ValueError):
                    store.list_records(**{"limit": 10, "after_profile_id": None, **options})

    def test_one_snapshot_keeps_inventory_and_history_coherent(self):
        first = self.mutate().record
        written = Event()

        def create():
            with self.provider.session() as writer:
                save_record = writer.routing_profiles.save

                def persisted(record):
                    save_record(record)
                    written.set()

                with patch.object(writer.routing_profiles, "save", persisted):
                    return self.mutate(session=writer).record

        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(session.routing_profiles.get(first.profile_id), first)
                future = pool.submit(create)
                self.assertTrue(written.wait(3), "writer did not reach its projection")
                self.assertEqual(
                    session.routing_profiles.list_records(limit=10, after_profile_id=None), (first,)
                )
            # A rollback-journal writer may wait for the snapshot to release.
            second = future.result(timeout=10)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                {
                    record.profile_id
                    for record in session.routing_profiles.list_records(
                        limit=10, after_profile_id=None
                    )
                },
                {first.profile_id, second.profile_id},
            )

    def test_missing_projection_cannot_hide_a_canonical_profile(self):
        record = self.mutate().record
        with self.provider.session() as session, session.transaction():
            session._connection.execute("DELETE FROM routing_profiles")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            with self.assertRaises(ValueError):
                session.routing_profiles.get(record.profile_id)
            with self.assertRaises(ValueError):
                session.routing_profiles.list_records(limit=10, after_profile_id=None)

    def test_unpublished_projection_cannot_be_saved(self):
        record = self.mutate().record
        with (
            self.provider.session() as session,
            session.transaction(),
            self.assertRaises(ValueError),
        ):
            session.routing_profiles.save(replace(record, document=document("Forged")))
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.routing_profiles.get(record.profile_id), record)

    def test_foreign_profile_participant_rejects_read_and_write(self):
        for boundary in ("read_snapshot", "transaction"):
            with (
                self.subTest(boundary=boundary),
                self.provider.session() as owner,
                self.provider.session() as other,
            ):
                owner.routing_profiles = other.routing_profiles
                with self.assertRaises(TransactionScopeError), getattr(owner, boundary)():
                    self.fail("foreign participant admitted")


class SQLiteRoutingStorageTests(RoutingStorageContract, unittest.TestCase):
    def setUp(self):
        native.SQLiteConversationStorageTests.setUp(self)
        self.prepare_target()

    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRoutingStorageTests(RoutingStorageContract, unittest.TestCase):
    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(self.drop_namespace)
        self.prepare_target()

    reopen = native.PostgreSQLConversationStorageTests.reopen

    def drop_namespace(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.destination, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.destination.namespace))
            )
