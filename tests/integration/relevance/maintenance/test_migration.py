from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from branespace.data_layer.sqlite.database.manager import (
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionValidationError,
)
from tests.integration.relevance.maintenance import test_coordination_sqlite as fixture
from tests.integration.relevance.maintenance._fixtures import metadata


class HostProjectionMigrationTests(unittest.TestCase):
    def test_0079_preserves_prior_rows_and_admits_exact_cross_route_base(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            migrations = tuple(item for item in load_migrations() if int(item.version) <= 79)
            with closing(connect_database(Path(tmpdir) / "migration.sqlite3")) as connection:
                self.assertEqual(run_migrations(connection, migrations[:-1]), 78)
                transactions = SQLiteUnitOfWork(connection)
                harness = SimpleNamespace(
                    runtime=SQLiteRuntimeStore(connection),
                    transactions=transactions,
                    store=SQLiteRelevanceHostProjectionCoordinationStore(
                        connection,
                        transactions=transactions,
                    ),
                )
                create = fixture.SQLiteHostProjectionCoordinationTests._create
                acquire = fixture.SQLiteHostProjectionCoordinationTests._acquire
                operate = fixture.SQLiteHostProjectionCoordinationTests._operate
                promote = fixture.SQLiteHostProjectionCoordinationTests._promote
                old = acquire(harness, create(harness, metadata(1), target=0))
                old = operate(
                    harness,
                    old,
                    operation_id="00000000-0000-4000-8000-000000000171",
                    kind=RelevanceHostProjectionOperationKind.FINALIZE,
                    start=0,
                    through=0,
                    batch=None,
                    indexed=0,
                    coverage=RelevanceHostProjectionCoverageState.COMPLETE,
                )
                old = promote(harness, old)
                successor = metadata(
                    2,
                    base=old.as_promoted_base_generation(),
                    runtime_character="6",
                )
                with self.assertRaises(RelevanceHostProjectionValidationError):
                    create(harness, successor, target=0)
                self.assertEqual(run_migrations(connection, migrations), 1)
                self.assertEqual(harness.store.get(old.job_id), old)
                fresh = create(harness, successor, target=0)
                self.assertEqual(fresh.base_generation, old.as_promoted_base_generation())
                self.assertNotEqual(fresh.maintenance_route_digest, old.maintenance_route_digest)
                self.assertEqual(run_migrations(connection, migrations), 0)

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
