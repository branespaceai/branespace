from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
)


class HostProjectionMigrationTests(unittest.TestCase):
    def test_0039_backfills_exact_domain_record_corpus_event_coordinates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            migrations = load_migrations()
            with closing(connect_database(Path(tmpdir) / "migration.sqlite3")) as connection:
                self.assertEqual(run_migrations(connection, migrations[:38]), 38)
                connection.executemany(
                    """
                    INSERT INTO events (
                        id, event_type, actor_id, source, payload_json, created_at
                    ) VALUES (?, ?, NULL, ?, '{}', ?)
                    """,
                    (
                        ("noise-1", "noise.created", "another.source", _NOW),
                        (
                            "record-1",
                            "crm.contact.created",
                            "kernel.domain_records",
                            _NOW,
                        ),
                        ("noise-2", "noise.created", "another.source", _NOW),
                        (
                            "record-2",
                            "crm.contact.replaced",
                            "kernel.domain_records",
                            _NOW,
                        ),
                    ),
                )
                sequences = tuple(
                    row["sequence"]
                    for row in connection.execute(
                        """
                        SELECT sequence
                        FROM events
                        WHERE source = 'kernel.domain_records'
                        ORDER BY sequence
                        """
                    )
                )
                connection.execute(
                    """
                    UPDATE plugin_domain_record_corpus_revision
                    SET revision = 2, latest_event_sequence = ?
                    WHERE singleton = 1
                    """,
                    (sequences[-1],),
                )

                self.assertEqual(run_migrations(connection, migrations[:39]), 1)
                rows = connection.execute(
                    """
                    SELECT corpus_revision, source_event_sequence
                    FROM plugin_domain_record_corpus_events
                    ORDER BY corpus_revision
                    """
                ).fetchall()

                self.assertEqual(
                    tuple(tuple(row) for row in rows),
                    ((1, sequences[0]), (2, sequences[1])),
                )
                indexes = {row["name"] for row in connection.execute("PRAGMA index_list(events)")}
                self.assertIn("events_source_sequence_idx", indexes)

    def test_0039_rejects_a_preexisting_watermark_ledger_disagreement(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            migrations = load_migrations()
            with closing(connect_database(Path(tmpdir) / "migration.sqlite3")) as connection:
                self.assertEqual(run_migrations(connection, migrations[:38]), 38)
                sequence = connection.execute(
                    """
                    INSERT INTO events (
                        id, event_type, actor_id, source, payload_json, created_at
                    ) VALUES (?, ?, NULL, ?, '{}', ?)
                    """,
                    (
                        "record-1",
                        "crm.contact.created",
                        "kernel.domain_records",
                        _NOW,
                    ),
                ).lastrowid
                connection.execute(
                    """
                    UPDATE plugin_domain_record_corpus_revision
                    SET revision = 2, latest_event_sequence = ?
                    WHERE singleton = 1
                    """,
                    (sequence,),
                )

                with self.assertRaisesRegex(MigrationError, "Migration 0039 failed"):
                    run_migrations(connection, migrations[:39])

                self.assertEqual(applied_migrations(connection)[-1].version, "0038")
                self.assertIsNone(
                    connection.execute(
                        """
                        SELECT 1
                        FROM sqlite_master
                        WHERE type = 'table'
                            AND name = 'plugin_domain_record_corpus_events'
                        """
                    ).fetchone()
                )


_NOW = "2026-09-04T12:00:00.000Z"


if __name__ == "__main__":
    unittest.main()
