"""Selected record change-feed coordinates and snapshot participant integrity."""

import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.domain_records.changes import (
    DomainRecordRelevanceChangeFeedUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.domain_records import test_selected_records as records
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class SelectedRecordFeedContract:
    arrange = records.SelectedRecordContract.arrange
    prepare = records.SelectedRecordContract.prepare
    prepare_record_schema = records.SelectedRecordContract.prepare_record_schema
    send = records.SelectedRecordContract.send
    create = records.SelectedRecordContract.create
    edit_projection = records.SelectedRecordContract.edit_projection

    def test_feed_uses_contiguous_corpus_revisions_and_canonical_events(self):
        self.prepare()
        created, _ = self.create()
        with self.storage.session() as session, session.transaction():
            for _ in range(5):
                session.events.append(
                    event_type="synthetic.noise",
                    actor_id=None,
                    source="synthetic.feed.fixture",
                    payload={"schema_version": 1},
                )
        result = self.send(
            "replace",
            record_id=created["record_id"],
            action_id=str(uuid4()),
            expected_revision=1,
            document={"title": "Second source version", "note": "Synthetic"},
        )
        self.assertEqual(result.status_code, 200, result.text)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            store = session.domain_record_changes
            (first,) = store.list_changes(after_revision=0, through_revision=2, limit=1)
            (second,) = store.list_changes(after_revision=1, through_revision=2, limit=1)
            self.assertEqual((first.corpus_revision, second.corpus_revision), (1, 2))
            self.assertGreater(second.event.sequence, first.event.sequence + 5)
            self.assertEqual(second.event, session.events.get_event(second.event.id))
            self.assertEqual(store.current_revision(), (2, second.event.sequence))
            self.assertEqual(second.event.payload["record_id"], created["record_id"])
            self.assertEqual(store.list_changes(after_revision=2, through_revision=2, limit=1), ())
            for values in (
                dict(after_revision=-1, through_revision=2, limit=1),
                dict(after_revision=0, through_revision=3, limit=1),
                dict(after_revision=0, through_revision=2, limit=257),
                dict(after_revision=True, through_revision=2, limit=1),
            ):
                with (
                    self.subTest(values=values),
                    self.assertRaises(DomainRecordRelevanceChangeFeedUnavailable),
                ):
                    store.list_changes(**values)

    def test_corrupt_watermark_does_not_publish_a_partial_feed(self):
        self.prepare()
        self.create()
        self.edit_projection("UPDATE plugin_domain_record_corpus_revision SET revision=?", (2,))
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(DomainRecordRelevanceChangeFeedUnavailable),
        ):
            session.domain_record_changes.list_changes(
                after_revision=0, through_revision=1, limit=1
            )

    def test_feed_from_another_connection_cannot_join_the_snapshot(self):
        with (
            self.storage.session(readonly=True) as first,
            self.storage.session(readonly=True) as second,
        ):
            first.domain_record_changes = second.domain_record_changes
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("foreign feed participant was admitted")


class SQLiteSelectedRecordFeedTests(SelectedRecordFeedContract, unittest.TestCase):
    setUp = records.SQLiteSelectedRecordTests.setUp
    prepare_record_schema = records.SQLiteSelectedRecordTests.prepare_record_schema


class PostgreSQLSelectedRecordFeedTests(SelectedRecordFeedContract, PostgreSQLRestoreFixture):
    def setUp(self):
        # Reuse only setup, without inheriting the real-provider retrieval tests.
        PostgreSQLRestoreFixture.setUp(self)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))
