from __future__ import annotations

import json
import sqlite3
import unittest
import uuid

from branespace.data_layer.sqlite.extensions.domain_records.store import (
    DomainRecordCorpusAdvanced,
    DomainRecordProjectionConflict,
    SQLiteDomainRecordProjectionStore,
)
from branespace.data_layer.sqlite.relevance.projections.domain_record_changes import (
    DOMAIN_RECORD_EVENT_SOURCE,
    DomainRecordRelevanceChangeFeedUnavailable,
    SQLiteDomainRecordRelevanceChangeStore,
)


class DomainRecordRelevanceChangeStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(
            """
            CREATE TABLE events (
                sequence INTEGER PRIMARY KEY,
                id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                actor_id TEXT,
                source TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE plugin_domain_record_corpus_revision (
                singleton INTEGER PRIMARY KEY,
                revision INTEGER NOT NULL,
                latest_event_sequence INTEGER NOT NULL
            );
            CREATE TABLE plugin_domain_record_corpus_events (
                corpus_revision INTEGER PRIMARY KEY,
                source_event_sequence INTEGER NOT NULL UNIQUE
            );
            CREATE TABLE plugin_domain_record_current (
                declaring_plugin_id TEXT NOT NULL,
                record_type_id TEXT NOT NULL,
                declaration_digest TEXT NOT NULL,
                record_id TEXT NOT NULL,
                lifecycle_state TEXT NOT NULL,
                PRIMARY KEY (declaring_plugin_id, record_type_id, record_id)
            );
            INSERT INTO plugin_domain_record_corpus_revision
                (singleton, revision, latest_event_sequence)
            VALUES (1, 0, 0);
            """
        )
        self.connection.commit()

    def tearDown(self) -> None:
        self.connection.close()

    def test_reads_bounded_domain_record_changes_by_corpus_revision(self) -> None:
        for _ in range(500):
            self._append(source="another.source", event_type="noise.created")
        first = self._append(
            source=DOMAIN_RECORD_EVENT_SOURCE,
            event_type="crm.contact.created",
        )
        for _ in range(750):
            self._append(source="another.source", event_type="noise.changed")
        second = self._append(
            source=DOMAIN_RECORD_EVENT_SOURCE,
            event_type="crm.contact.replaced",
        )
        for _ in range(250):
            self._append(source="another.source", event_type="noise.finished")
        self.connection.execute(
            """
            UPDATE plugin_domain_record_corpus_revision
            SET revision = 2, latest_event_sequence = ?
            WHERE singleton = 1
            """,
            (second,),
        )
        self.connection.executemany(
            """
            INSERT INTO plugin_domain_record_corpus_events (
                corpus_revision, source_event_sequence
            ) VALUES (?, ?)
            """,
            ((1, first), (2, second)),
        )

        store = SQLiteDomainRecordRelevanceChangeStore(self.connection)

        self.assertEqual(store.current_revision(), (2, second))
        changes = store.list_changes(after_revision=0, through_revision=2, limit=1)
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0].corpus_revision, 1)
        self.assertEqual(changes[0].event.sequence, first)
        changes = store.list_changes(after_revision=1, through_revision=2, limit=2)
        self.assertEqual(
            tuple((item.corpus_revision, item.event.sequence) for item in changes),
            ((2, second),),
        )

    def test_rejects_a_corpus_watermark_that_is_not_the_source_head(self) -> None:
        first = self._append(
            source=DOMAIN_RECORD_EVENT_SOURCE,
            event_type="crm.contact.created",
        )
        self._append(
            source=DOMAIN_RECORD_EVENT_SOURCE,
            event_type="crm.contact.replaced",
        )
        self.connection.execute(
            """
            UPDATE plugin_domain_record_corpus_revision
            SET revision = 2, latest_event_sequence = ?
            WHERE singleton = 1
            """,
            (first,),
        )
        self.connection.executemany(
            """
            INSERT INTO plugin_domain_record_corpus_events (
                corpus_revision, source_event_sequence
            ) VALUES (?, ?)
            """,
            ((1, first), (2, first + 1)),
        )

        with self.assertRaises(DomainRecordRelevanceChangeFeedUnavailable):
            SQLiteDomainRecordRelevanceChangeStore(self.connection).current_revision()

    def test_rejects_a_requested_target_beyond_the_canonical_head(self) -> None:
        with self.assertRaises(DomainRecordRelevanceChangeFeedUnavailable):
            SQLiteDomainRecordRelevanceChangeStore(self.connection).list_changes(
                after_revision=0,
                through_revision=1,
                limit=1,
            )

    def test_corpus_advance_and_event_mapping_share_the_caller_transaction(self) -> None:
        sequence = self._append(
            source=DOMAIN_RECORD_EVENT_SOURCE,
            event_type="crm.contact.created",
        )
        self.connection.commit()
        projections = SQLiteDomainRecordProjectionStore(self.connection)

        self.connection.execute("BEGIN")
        self.assertEqual(
            projections.advance_corpus_revision(source_event_sequence=sequence),
            1,
        )
        self.connection.rollback()

        self.assertEqual(projections.corpus_revision(), (0, 0))
        self.assertIsNone(
            self.connection.execute("SELECT 1 FROM plugin_domain_record_corpus_events").fetchone()
        )

        self.connection.execute("BEGIN")
        self.assertEqual(
            projections.advance_corpus_revision(source_event_sequence=sequence),
            1,
        )
        self.connection.commit()
        self.assertEqual(projections.corpus_revision(), (1, sequence))
        mapping = self.connection.execute(
            """
            SELECT source_event_sequence
            FROM plugin_domain_record_corpus_events
            WHERE corpus_revision = 1
            """
        ).fetchone()
        self.assertIsNotNone(mapping)
        assert mapping is not None
        self.assertEqual(mapping["source_event_sequence"], sequence)

    def test_counts_only_exact_live_declaration_lanes_at_one_corpus_revision(
        self,
    ) -> None:
        current_digest = "sha256:" + ("1" * 64)
        other_digest = "sha256:" + ("2" * 64)
        self.connection.execute(
            """
            UPDATE plugin_domain_record_corpus_revision
            SET revision = 12, latest_event_sequence = 12
            WHERE singleton = 1
            """
        )
        self.connection.execute(
            """
            WITH RECURSIVE numbers(value) AS (
                SELECT 1
                UNION ALL
                SELECT value + 1 FROM numbers WHERE value < 3000
            )
            INSERT INTO plugin_domain_record_current (
                declaring_plugin_id,
                record_type_id,
                declaration_digest,
                record_id,
                lifecycle_state
            )
            SELECT
                'crm.records',
                'crm.contact',
                ?,
                printf('contact-%04d', value),
                'active'
            FROM numbers
            """,
            (current_digest,),
        )
        self.connection.executemany(
            """
            INSERT INTO plugin_domain_record_current (
                declaring_plugin_id,
                record_type_id,
                declaration_digest,
                record_id,
                lifecycle_state
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                ("crm.records", "crm.contact", other_digest, "stale", "active"),
                ("crm.records", "crm.company", current_digest, "deleted", "tombstoned"),
                ("other.records", "crm.contact", current_digest, "other", "active"),
            ),
        )

        store = SQLiteDomainRecordProjectionStore(self.connection)
        self.assertEqual(
            store.count_active_records_for_declarations(
                declaring_plugin_id="crm.records",
                declaration_identities=(
                    ("crm.contact", current_digest),
                    ("crm.company", current_digest),
                ),
                expected_corpus_revision=12,
            ),
            (3000, 0),
        )
        with self.assertRaisesRegex(
            DomainRecordCorpusAdvanced,
            "corpus advanced",
        ):
            store.count_active_records_for_declarations(
                declaring_plugin_id="crm.records",
                declaration_identities=(("crm.contact", current_digest),),
                expected_corpus_revision=11,
            )
        with self.assertRaises(DomainRecordProjectionConflict) as raised:
            store.count_active_records_for_declarations(
                declaring_plugin_id="crm.records",
                declaration_identities=(("crm.contact", current_digest),),
                expected_corpus_revision=13,
            )
        self.assertNotIsInstance(raised.exception, DomainRecordCorpusAdvanced)
        self.connection.execute("DELETE FROM plugin_domain_record_corpus_revision")
        with self.assertRaises(DomainRecordProjectionConflict) as raised:
            store.count_active_records_for_declarations(
                declaring_plugin_id="crm.records",
                declaration_identities=(("crm.contact", current_digest),),
                expected_corpus_revision=11,
            )
        self.assertNotIsInstance(raised.exception, DomainRecordCorpusAdvanced)

    def _append(self, *, source: str, event_type: str) -> int:
        cursor = self.connection.execute(
            """
            INSERT INTO events (
                id, event_type, actor_id, source, payload_json, created_at
            ) VALUES (?, ?, NULL, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                event_type,
                source,
                json.dumps({"schema_version": 1}),
                "2026-09-04T00:00:00.000Z",
            ),
        )
        return int(cursor.lastrowid)


if __name__ == "__main__":
    unittest.main()
