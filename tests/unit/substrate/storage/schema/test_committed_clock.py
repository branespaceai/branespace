"""Real SQLite all-table committed evidence, independent of local write counts."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.common.transactions.query_parts import statement
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    initialize_database,
)
from branespace.data_layer.sqlite.transactions.change_tracking import (
    CLOCK_TABLE,
    decode_revision,
    revision_query_parts,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class SQLiteCommittedClockTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = initialize_database(Path(self.directory))
        self.writer = connect_existing_database(self.path, statement_cache=False)
        self.reader = connect_existing_database(self.path, statement_cache=False)
        self.addCleanup(self.reader.close)
        self.addCleanup(self.writer.close)

    def revision(self, connection=None):
        sql, parameters = statement((revision_query_parts(),), dialect="sqlite", maximum_rows=1)
        return decode_revision((connection or self.reader).execute(sql, parameters).fetchall())

    def _clock_phase(self):
        from branespace.data_layer.common.transactions.fact_readers import FactComponents
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        unit = SQLiteUnitOfWork(self.reader)
        session = SimpleNamespace(
            transactions=unit,
            _connection=self.reader,
            _fact_components=FactComponents("sqlite"),
            require_coherent_read=lambda: None,
        )
        phase = StorageObservationPhase(
            session=session,
            scope=None,
            observation=None,
            observe=lambda: self.reader.total_changes,
            active=lambda: True,
        )
        unit._storage_phase = phase
        self.addCleanup(phase.close)
        return session, phase

    def test_replaced_counter_reader_keeps_fresh_native_guard(self):
        from branespace.data_layer.common.transactions.fact_readers import read_committed_revision

        session, _ = self._clock_phase()
        read_committed_revision(session, dialect="sqlite")
        original = session._fact_components.read

        def replaced(connection, sql, parameters):
            records = original(connection, sql, parameters)
            connection.execute(
                "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
            )
            return records

        session._fact_components.read = replaced
        with self.assertRaises(TransactionScopeError):
            read_committed_revision(session, dialect="sqlite")

    def test_pre_clock_dynamic_layout_refuses_migration_without_rewriting_receipts(self):
        from branespace.data_layer.sqlite.database.manager import (
            MigrationError,
            load_migrations,
            run_migrations,
        )

        migrations = tuple(load_migrations())
        clock_index = next(
            index
            for index, migration in enumerate(migrations)
            if migration.name == "storage_change_clock"
        )
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as connection:
            connection.row_factory = sqlite3.Row
            run_migrations(connection, migrations[:clock_index])
            self.assertIsNone(
                connection.execute(
                    "SELECT name FROM sqlite_schema WHERE name=?", (CLOCK_TABLE,)
                ).fetchone()
            )
            connection.execute("CREATE TABLE dr_fixture(canonical_receipt TEXT NOT NULL)")
            connection.execute("INSERT INTO dr_fixture VALUES('original layout receipt')")
            before = connection.execute(
                "SELECT * FROM kernel_migrations ORDER BY version"
            ).fetchall()
            with self.assertRaisesRegex(MigrationError, "fresh_dynamic_layouts"):
                run_migrations(connection, migrations)
            self.assertEqual(
                connection.execute("SELECT * FROM dr_fixture").fetchone()[0],
                "original layout receipt",
            )
            self.assertEqual(
                connection.execute("SELECT * FROM kernel_migrations ORDER BY version").fetchall(),
                before,
            )
            self.assertIsNone(
                connection.execute(
                    "SELECT name FROM sqlite_schema WHERE name=?", (CLOCK_TABLE,)
                ).fetchone()
            )

    def test_record_preparation_failure_stays_nonready_until_verified_retry(self):

        from branespace.data_layer.sqlite.database.manager import database_path
        from branespace.data_layer.sqlite.extensions.domain_records.preparation import SchemaJournal
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from tests.integration.domain_records.test_selected_records import SQLiteSelectedRecordTests

        fixture = SQLiteSelectedRecordTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        with (
            patch.object(SchemaJournal, "settle", side_effect=RuntimeError("fixture DDL outcome")),
            self.assertRaisesRegex(RuntimeError, "fixture DDL outcome"),
        ):
            fixture.prepare()
        with closing(connect_existing_database(database_path(fixture.home))) as connection:
            before = connection.execute(
                "SELECT revision,complete FROM core_schema_current"
            ).fetchone()
            self.assertEqual(before["complete"], 0)
            self.assertIsNone(
                connection.execute(
                    "SELECT name FROM sqlite_schema WHERE type='table' AND name GLOB 'dr_*' LIMIT 1"
                ).fetchone()
            )
        with (
            self.assertRaises(ConversationStorageError),
            fixture.storage.runtime_session(readonly=True),
        ):
            self.fail("ordinary runtime admitted an incomplete profile")
        fixture.prepare_record_schema()
        with closing(connect_existing_database(database_path(fixture.home))) as connection:
            after = connection.execute(
                "SELECT revision,complete FROM core_schema_current"
            ).fetchone()
            self.assertEqual(after["complete"], 1)
            self.assertGreater(after["revision"], before["revision"])
            self.assertIsNotNone(
                connection.execute(
                    "SELECT name FROM sqlite_schema WHERE type='table' AND name GLOB 'dr_*' LIMIT 1"
                ).fetchone()
            )


if __name__ == "__main__":
    unittest.main()
