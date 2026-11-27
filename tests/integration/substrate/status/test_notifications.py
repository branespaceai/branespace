from __future__ import annotations

import importlib.util
import shutil
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.notifications.repository import (
    SQLiteNotificationRepository,
)
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.notifications import (
    NOTIFICATION_SOURCE,
    NotificationConflict,
    NotificationDraft,
    NotificationEvidence,
    NotificationsUnavailable,
)
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.status.notifications import NotificationService


def compose(connection):
    store = SQLiteNotificationRepository(connection)
    transactions = SQLiteUnitOfWork(connection)
    service = NotificationService(
        store,
        SQLiteEventStore(connection),
        SQLiteBraneStore(connection),
        SQLiteRelationStore(connection),
        transactions,
    )
    return service, store, transactions


class NotificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline_directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.baseline_directory.cleanup)
        cls.baseline = Path(cls.baseline_directory.name) / "baseline.sqlite3"
        connection = connect_database(cls.baseline)
        try:
            run_migrations(connection, load_migrations())
        finally:
            connection.close()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "notifications.sqlite3"
        shutil.copyfile(self.baseline, self.path)
        self.connection = connect_database(self.path)
        self.addCleanup(self.connection.close)
        self.service, self.store, self.transactions = compose(self.connection)
        self.draft = NotificationDraft(
            source_kind="kernel",
            source_id="relevance.maintenance",
            source_key="job-a.completed",
            title="Index ready",
            body="Related items are ready.",
            severity="success",
            evidence=(NotificationEvidence("job", "job-a"),),
        )

    def publish(self, draft=None):
        with self.transactions.transaction() as scope:
            return self.service.publish(draft or self.draft, scope=scope)

    def test_attention_validates_existing_evidence_without_reprojecting_links(self):
        notice = self.publish()
        with (
            patch(
                "branespace.kernel.services.status.notifications.project_notification_links",
                side_effect=AssertionError("attention must not rewrite publication projections"),
            ),
            self.transactions.transaction() as scope,
        ):
            read = self.service.mark_read(notice.notification_id, scope=scope)
            dismissed = self.service.dismiss(notice.notification_id, scope=scope)
        self.assertTrue(read.is_read)
        self.assertTrue(dismissed.is_dismissed)
        self.connection.execute(
            "DELETE FROM relation_participants WHERE target_id=?", (notice.notification_id,)
        )
        with self.assertRaises(NotificationsUnavailable), self.transactions.transaction() as scope:
            self.service.mark_read(notice.notification_id, scope=scope)

    def test_page_evidence_is_one_set_read_and_missing_evidence_still_refuses(self):
        notices = [
            self.publish(replace(self.draft, source_key=f"page-{index}")) for index in range(51)
        ]
        statements = []
        self.connection.set_trace_callback(statements.append)
        try:
            page = self.service.list_page(limit=50)
        finally:
            self.connection.set_trace_callback(None)
        self.assertEqual(len(page.items), 50)
        self.assertTrue(page.has_more)
        self.assertEqual(sum(sql.lstrip().upper().startswith("SELECT") for sql in statements), 3)
        # Also validate the extra pagination witness, not only the visible rows.
        self.connection.execute(
            "DELETE FROM relation_participants WHERE target_id=?", (notices[0].notification_id,)
        )
        with self.assertRaises(NotificationsUnavailable):
            self.service.list_page(limit=50)

    def test_dismissed_history_does_not_increase_inbox_page_work(self):
        samples = []
        for target in (0, 32, 512):
            for index in range(0 if not samples else samples[-1][0], target):
                notice = self.publish(replace(self.draft, source_key=f"dismissed-{index}"))
                with self.transactions.transaction() as scope:
                    self.service.dismiss(notice.notification_id, scope=scope)
            steps = [0]
            statements = []

            def progress(steps=steps):
                steps[0] += 1
                return 0

            self.connection.set_progress_handler(progress, 1)
            self.connection.set_trace_callback(statements.append)
            try:
                self.assertEqual(self.service.list_page(limit=1).items, ())
                self.assertEqual(
                    self.service.list_page(limit=1, attention_filter="unread").items, ()
                )
            finally:
                self.connection.set_progress_handler(None, 0)
                self.connection.set_trace_callback(None)
            self.assertEqual(sum(sql.lstrip().startswith("SELECT") for sql in statements), 4)
            samples.append((target, steps[0]))
        self.assertLessEqual(samples[-1][1], samples[0][1] + 100, samples)

    def test_native_physical_counts_and_publication_order_are_protected(self):
        import sqlite3

        from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer

        self.connection.set_authorizer(runtime_authorizer)
        notice = self.publish()
        with self.assertRaises(sqlite3.DatabaseError):
            self.connection.execute("UPDATE notification_projection_state SET actual_notices=0")
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute("UPDATE notification_attention SET published_event_sequence=0")
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute("UPDATE notifications SET published_event_sequence=0")
        self.assertEqual(self.service.list_page().items, (notice,))

    def test_update_replace_cannot_hide_an_older_attention_row(self):
        import sqlite3

        from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer

        older = self.publish()
        newer = self.publish(replace(self.draft, source_key="newer"))
        before = self.service.list_page()
        self.assertEqual(self.connection.execute("PRAGMA recursive_triggers").fetchone()[0], 0)
        self.connection.set_authorizer(runtime_authorizer)
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE OR REPLACE notification_attention SET notification_id=?,"
                "published_event_sequence=?,last_event_sequence=? WHERE notification_id=?",
                (
                    newer.notification_id,
                    newer.published_sequence,
                    newer.published_sequence,
                    older.notification_id,
                ),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE OR REPLACE notifications SET notification_id=?,published_event_sequence=? "
                "WHERE notification_id=?",
                (newer.notification_id, newer.published_sequence, older.notification_id),
            )
        self.assertEqual(self.service.list_page(), before)
        self.assertEqual(self.service.unread_count(), 2)

    def test_forward_migration_backfills_existing_attention_without_replay(self):
        notices = [self.publish(replace(self.draft, source_key=f"prior-{i}")) for i in range(3)]
        with self.transactions.transaction() as scope:
            self.service.mark_read(notices[0].notification_id, scope=scope)
            self.service.dismiss(notices[1].notification_id, scope=scope)
        expected = self.service.list_page(include_dismissed=True)
        old = connect_database(self.path.parent / "prior.sqlite3")
        self.addCleanup(old.close)
        migrations = load_migrations()
        run_migrations(old, [m for m in migrations if m.version < "0033"])
        # Copy actual canonical fixture rows into the genuine previous schema.
        # Explicit old columns omit only the newly introduced derived fields.
        for table in (
            "events",
            "branes",
            "relations",
            "relation_participants",
            "notifications",
            "notification_attention",
            "notification_projection",
        ):
            columns = [row["name"] for row in old.execute(f"PRAGMA table_info({table})")]
            old.execute(f"DELETE FROM {table}")
            source_rows = self.connection.execute(
                f"SELECT {','.join(columns)} FROM {table}"
            ).fetchall()
            old.executemany(
                f"INSERT INTO {table}({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
                [tuple(row) for row in source_rows],
            )
        run_migrations(old, migrations)
        service, _, _ = compose(old)
        self.assertEqual(service.list_page(include_dismissed=True), expected)
        self.assertEqual(
            tuple(old.execute("SELECT * FROM notification_projection_state").fetchone()),
            (1, 3, 3, 2, 1),
        )

    def test_notice_survives_reopen_and_dismissal_rebuild(self):
        notice = self.publish()
        self.assertEqual(self.service.unread_count(), 1)
        with self.transactions.transaction() as scope:
            self.service.dismiss(notice.notification_id, scope=scope)
        self.assertEqual(self.service.unread_count(), 0)
        self.assertEqual(self.service.list_page().items, ())
        other = connect_database(self.path)
        try:
            service, store, transactions = compose(other)
            before = service.list_page(include_dismissed=True)
            with transactions.transaction():
                store.rebuild()
            after = service.list_page(include_dismissed=True)
            self.assertEqual(after, before)
            self.assertTrue(after.items[0].is_dismissed)
            self.assertTrue(after.items[0].is_read)
        finally:
            other.close()

    def test_publication_is_idempotent_but_conflicting_content_is_rejected(self):
        notice = self.publish()
        self.assertEqual(self.publish(), notice)
        with self.assertRaises(NotificationConflict):
            self.publish(replace(self.draft, body="Changed message"))
        self.assertEqual(self.service.unread_count(), 1)

    def test_missing_projection_is_unavailable_not_empty(self):
        self.publish()
        self.connection.execute("DELETE FROM notification_attention")
        with self.assertRaises(NotificationsUnavailable):
            self.service.list_page()

    def test_read_and_dismiss_are_monotonic_idempotent_across_connections(self):
        notice = self.publish()
        barrier = threading.Barrier(2)
        errors = []

        def update(method):
            connection = connect_database(self.path)
            try:
                service, _, transactions = compose(connection)
                barrier.wait(timeout=3)
                with transactions.transaction() as scope:
                    getattr(service, method)(notice.notification_id, scope=scope)
            except Exception as exc:
                errors.append(exc)
            finally:
                connection.close()

        threads = [
            threading.Thread(target=update, args=(method,)) for method in ("mark_read", "dismiss")
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        current = self.store.get(notice.notification_id)
        self.assertIsNotNone(current.dismissed_at)
        self.assertIsNotNone(current.read_at)
        for method in ("mark_read", "dismiss"):
            with self.transactions.transaction() as scope:
                self.assertEqual(
                    getattr(self.service, method)(notice.notification_id, scope=scope), current
                )
        self.assertEqual(self.publish(), current)
        self.assertEqual(self.service.unread_count(), 0)

    def test_live_pagination_uses_publication_order_and_filters_before_limit(self):
        notices = [
            self.publish(replace(self.draft, source_key=f"job-{index}.completed"))
            for index in range(5)
        ]
        with self.transactions.transaction() as scope:
            self.service.mark_read(notices[0].notification_id, scope=scope)
            self.service.dismiss(notices[3].notification_id, scope=scope)
        first = self.service.list_page(limit=2)
        self.assertEqual(
            [item.notification_id for item in first.items],
            [notices[4].notification_id, notices[2].notification_id],
        )
        self.assertTrue(first.has_more)
        second = self.service.list_page(limit=2, before=first.next_cursor)
        self.assertEqual(
            [item.notification_id for item in second.items],
            [notices[1].notification_id, notices[0].notification_id],
        )
        self.assertFalse(second.has_more)
        self.assertIsNone(second.next_cursor)
        self.assertEqual(first.unread_count, 3)
        self.assertEqual(first.revision, second.revision)
        history = self.service.list_page(include_dismissed=True)
        self.assertEqual(
            [item.notification_id for item in history.items],
            [item.notification_id for item in reversed(notices)],
        )

    def test_dedup_is_source_scoped_and_binds_provenance(self):
        first = self.publish()
        second = self.publish(replace(self.draft, source_kind="plugin"))
        third = self.publish(replace(self.draft, source_id="another.owner"))
        self.assertEqual(
            len({first.notification_id, second.notification_id, third.notification_id}), 3
        )
        for change in (
            {"source_scope": "hook.changed"},
            {"release_id": "sha256:changed"},
            {"evidence": ()},
            {"severity": "warning"},
        ):
            with self.subTest(change=change), self.assertRaises(NotificationConflict):
                self.publish(replace(self.draft, **change))
        self.assertEqual(self.service.unread_count(), 3)

    def test_publication_rolls_back_all_facts_and_requires_exact_transaction(self):
        with self.assertRaises(TransactionScopeError):
            self.service.publish(self.draft, scope=None)
        with (
            self.assertRaisesRegex(RuntimeError, "simulated rollback"),
            self.transactions.transaction() as scope,
        ):
            self.service.publish(self.draft, scope=scope)
            raise RuntimeError("simulated rollback")
        self.assertEqual(self.service.list_page().items, ())
        self.assertIsNone(SQLiteBraneStore(self.connection).get_brane(self.draft.notification_id))
        self.assertEqual(SQLiteEventStore(self.connection).list_events(), ())

    def test_projection_corruption_is_rejected_and_rebuild_uses_canonical_content(self):
        first = self.publish()
        self.connection.execute("UPDATE notifications SET title='Incorrect title'")
        with self.assertRaises(NotificationsUnavailable):
            self.service.list_page()
        with self.transactions.transaction():
            self.store.rebuild()
        self.assertEqual(self.service.list_page().items, (first,))

    def test_missing_older_row_does_not_appear_as_complete_history(self):
        first = self.publish()
        self.publish(replace(self.draft, source_key="job-b.completed"))
        with self.transactions.transaction():
            self.connection.execute(
                "DELETE FROM notification_attention WHERE notification_id=?",
                (first.notification_id,),
            )
            self.connection.execute(
                "DELETE FROM notifications WHERE notification_id=?", (first.notification_id,)
            )
        with self.assertRaises(NotificationsUnavailable):
            self.service.list_page(include_dismissed=True)
        with self.assertRaises(NotificationsUnavailable):
            self.service.unread_count()

    def test_missing_explicit_or_plugin_origin_evidence_requires_rebuild(self):
        for draft in (self.draft, replace(self.draft, source_kind="plugin", evidence=())):
            with self.subTest(source_kind=draft.source_kind):
                notice = self.publish(draft)
                self.connection.execute(
                    "DELETE FROM relations WHERE relation_type='core.notification.evidence'"
                )
                with self.assertRaises(NotificationsUnavailable):
                    self.service.list_page()
                with self.assertRaises(NotificationsUnavailable):
                    self.store.get(notice.notification_id)
                with self.transactions.transaction():
                    self.store.rebuild()
                self.assertIn(notice, self.service.list_page().items)

    def test_conflicting_evidence_cannot_be_read_or_silently_rebuilt(self):
        notice = self.publish()
        self.connection.execute(
            "UPDATE relation_participants SET target_id='job-other' "
            "WHERE role='evidence' AND relation_id IN "
            "(SELECT id FROM relations WHERE relation_type='core.notification.evidence')"
        )
        with self.assertRaises(NotificationsUnavailable):
            self.service.list_page()
        with self.assertRaises(NotificationConflict), self.transactions.transaction():
            self.store.rebuild()
        with self.assertRaises(NotificationsUnavailable):
            self.store.get(notice.notification_id)

    def test_unknown_canonical_event_cannot_be_rebuilt_or_hidden_as_empty(self):
        with self.transactions.transaction():
            SQLiteEventStore(self.connection).append(
                source=NOTIFICATION_SOURCE,
                event_type="core.notification.future_event",
                actor_id="local.operator",
                payload={"notification_id": self.draft.notification_id},
            )
        with self.assertRaises(NotificationsUnavailable):
            self.service.list_page()
        with self.assertRaises(ValueError), self.transactions.transaction():
            self.store.rebuild()

    def test_text_bounds_and_closed_values_are_validated_before_persistence(self):
        changes = (
            {"title": ""},
            {"title": "x" * 161},
            {"body": "x" * 2001},
            {"title": " leading"},
            {"title": "a\nb"},
            {"body": "bad\u202edata"},
            {"body": "bad\x00data"},
            {"body": SecretValue("sensitive-test-value")},
            {"body": "sk-examplecredentialvalue"},
            {"severity": "critical"},
            {"source_kind": "browser"},
            {"source_key": "x" * 129},
        )
        for change in changes:
            with self.subTest(field=next(iter(change))), self.assertRaises((TypeError, ValueError)):
                self.publish(replace(self.draft, **change))
        self.assertEqual(self.service.unread_count(), 0)
        self.assertEqual(self.publish(replace(self.draft, body="")).body, "")

    def test_page_and_attention_scopes_are_closed(self):
        notice = self.publish()
        for options in (
            {"limit": 0},
            {"limit": 101},
            {"limit": True},
            {"before": "0"},
            {"before": "01"},
            {"before": "-1"},
            {"before": "1 OR 1=1"},
            {"include_dismissed": "yes"},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.service.list_page(**options)
        with self.assertRaises(ValueError), self.transactions.transaction() as scope:
            self.service.mark_read(notice.notification_id, scope=scope, actor_id="browser.a")
        for action in ("read", "dismiss"):
            with self.subTest(action=action):
                with self.assertRaises(TransactionScopeError):
                    self.service.change_attention_batch(
                        action=action, through_revision=notice.last_event_sequence, scope=None
                    )
                with self.transactions.transaction() as scope, self.assertRaises(ValueError):
                    self.service.change_attention_batch(
                        action=action,
                        through_revision=notice.last_event_sequence,
                        scope=scope,
                        actor_id="browser.a",
                    )
        self.assertEqual(self.service.unread_count(), 1)

    @unittest.skipUnless(
        importlib.util.find_spec("oracledb"), "requires the optional Oracle driver"
    )
    def test_oracle_empty_lobs_decode_as_empty_text_with_native_length_proof(self):
        owner, row, notice = self.oracle_projection(body="")
        self.assertEqual(owner._decode(row), notice)
        for field in ("source_scope", "release_id", "body"):
            row[field] = None
            row[f"{field}_length"] = 0
        # python-oracledb returns None for a non-NULL, zero-length CLOB when
        # fetch_lobs=False. The exact native length distinguishes SQL NULL.
        self.assertEqual(owner._decode(row), notice)
        self.assertEqual(self.service.list_page().items, (notice,))

    @unittest.skipUnless(
        importlib.util.find_spec("oracledb"), "requires the optional Oracle driver"
    )
    def test_oracle_empty_lob_conversion_preserves_null_and_canonical_mismatch_rejection(self):
        owner, row, _ = self.oracle_projection()
        for field in ("source_scope", "release_id", "body"):
            for length in (None, 1):
                with (
                    self.subTest(field=field, length=length),
                    self.assertRaises(NotificationsUnavailable),
                ):
                    owner._decode({**row, field: None, f"{field}_length": length})
        for changed in (
            {"body": None, "body_length": 0},
            {"source_scope": "foreign-scope", "source_scope_length": 13},
            {"title": None},
        ):
            with self.subTest(change=changed), self.assertRaises(NotificationsUnavailable):
                owner._decode({**row, **changed})
        without_length = {**row, "source_scope": None}
        del without_length["source_scope_length"]
        with self.assertRaises(NotificationsUnavailable):
            owner._decode(without_length)

    def test_oracle_graph_receipt_distinguishes_empty_text_from_missing_text(self):
        from branespace.data_layer.common.agent_custody.graph_sets.notifications import (
            NoticeProjection,
        )

        projection = NoticeProjection(replace(self.draft, body=""))
        row = {"notice_" + field: value for field, value in projection.values().items()}
        row.update(
            sequence=7,
            notice_published_event_sequence=7,
            attention_revision=1,
            attention_last_event_sequence=7,
            attention_published_event_sequence=7,
        )
        for field in ("source_scope", "release_id", "body"):
            row["notice_" + field] = None
            row["notice_" + field + "_length"] = 0
        projection.require_receipt(row, dialect="oracle")
        for field in ("source_scope", "release_id", "body"):
            for length in (None, 1):
                with (
                    self.subTest(field=field, length=length),
                    self.assertRaises(NotificationConflict),
                ):
                    projection.require_receipt(
                        {**row, "notice_" + field + "_length": length}, dialect="oracle"
                    )
        missing_length = dict(row)
        del missing_length["notice_body_length"]
        with self.assertRaises(NotificationConflict):
            projection.require_receipt(missing_length, dialect="oracle")
        with self.assertRaises(NotificationConflict):
            NoticeProjection(self.draft).require_receipt(row, dialect="oracle")
        with self.assertRaises(NotificationConflict):
            projection.require_receipt(row, dialect="sqlite")

    def oracle_projection(self, **changes):
        from branespace.data_layer.oracle.substrate.notifications import (
            OracleNotificationRepository,
        )
        from branespace.data_layer.sqlite.substrate.notifications.repository import _SELECT

        notice = self.publish(replace(self.draft, evidence=(), **changes))
        row = dict(self.connection.execute(_SELECT).fetchone())
        for field in ("source_scope", "release_id", "body"):
            row[f"{field}_length"] = len(row[field])
        return OracleNotificationRepository(None, None), row, notice


if __name__ == "__main__":
    unittest.main()
