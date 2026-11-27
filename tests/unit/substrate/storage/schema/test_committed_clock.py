"""Real SQLite all-table committed evidence, independent of local write counts."""

import sqlite3
import subprocess
import sys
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
from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer
from branespace.data_layer.sqlite.transactions.change_tracking import (
    CLOCK_TABLE,
    MAX_REVISION,
    change_tracking_eligible,
    decode_revision,
    revision_query_parts,
    trigger_name,
    trigger_sql,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class SQLiteCommittedClockTests(unittest.TestCase):
    def test_runtime_availability_clock_is_readonly_and_detects_another_writer(self):
        self.reader.set_authorizer(runtime_authorizer)
        before = self.reader.execute("PRAGMA main.data_version").fetchone()[0]
        self.writer.execute("CREATE TABLE availability_probe (value INTEGER)")
        self.writer.commit()
        after = self.reader.execute("PRAGMA main.data_version").fetchone()[0]
        self.assertGreater(after, before)
        for sql in (
            "PRAGMA data_version=1",
            "PRAGMA schema_version=1",
            "PRAGMA writable_schema=ON",
        ):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                self.reader.execute(sql)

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

    def test_physical_audit_rejects_missing_and_replaced_clock_trigger(self):
        self.assertTrue(change_tracking_eligible(self.reader))
        name = trigger_name("events", "INSERT")
        original = self.writer.execute(
            "SELECT sql FROM sqlite_master WHERE name=?", (name,)
        ).fetchone()[0]
        self.writer.execute(f'DROP TRIGGER "{name}"')
        self.assertFalse(change_tracking_eligible(self.reader))
        self.writer.execute(f'CREATE TRIGGER "{name}" BEFORE INSERT ON events BEGIN SELECT 1; END')
        self.assertFalse(change_tracking_eligible(self.reader))
        self.writer.execute(f'DROP TRIGGER "{name}"')
        self.writer.execute(original)
        self.assertTrue(change_tracking_eligible(self.reader))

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

    def test_counter_reads_once_in_segment_and_again_after_callback_checkpoint(self):
        from branespace.data_layer.common.transactions.fact_readers import read_committed_revision

        session, phase = self._clock_phase()
        statements = []
        self.reader.set_trace_callback(statements.append)
        first = read_committed_revision(session, dialect="sqlite")
        self.assertEqual(read_committed_revision(session, dialect="sqlite"), first)

        def counter_reads():
            return sum("JOIN core_storage_changes c" in sql for sql in statements)

        self.assertEqual(counter_reads(), 1)
        with patch.object(phase, "_observe", wraps=phase._observe) as native:
            checkpoint = phase.checkpoint(None)
            phase.require_unchanged(None, checkpoint)
            self.assertEqual(native.call_count, 2)
        self.assertEqual(read_committed_revision(session, dialect="sqlite"), first)
        self.assertEqual(counter_reads(), 1)
        checkpoint = phase.checkpoint(None)
        self.reader.execute(
            "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
        )
        with self.assertRaises(TransactionScopeError):
            phase.require_unchanged(None, checkpoint)
        self.assertNotEqual(read_committed_revision(session, dialect="sqlite"), first)
        self.assertEqual(counter_reads(), 2)
        phase.close()
        with self.assertRaises(TransactionScopeError):
            read_committed_revision(session, dialect="sqlite")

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

    def test_replaced_counter_row_extractor_cannot_hide_behind_warm_clock(self):
        from branespace.data_layer.common.transactions import fact_readers

        session, phase = self._clock_phase()
        self.assertIsNotNone(fact_readers.read_committed_revision(session, dialect="sqlite"))
        with (
            patch.object(
                fact_readers,
                "cursor_records",
                side_effect=TransactionScopeError("substituted extractor veto"),
            ) as extractor,
            patch.object(phase, "_observe", wraps=phase._observe) as native,
            self.assertRaisesRegex(TransactionScopeError, "substituted extractor veto"),
        ):
            fact_readers.read_committed_revision(session, dialect="sqlite")
        extractor.assert_called_once()
        self.assertGreater(native.call_count, 0)

    def test_rebound_counter_receiver_and_statement_builder_keep_native_guards(self):
        from branespace.data_layer.common.transactions import fact_readers

        session, phase = self._clock_phase()
        foreign = fact_readers.FactComponents("sqlite")
        original_read = foreign.read

        def mutating_read(connection, sql, parameters, **_):
            foreign.statements = None
            try:
                records = original_read(connection, sql, parameters)
            finally:
                foreign.statements = SimpleNamespace(rows=mutating_read)
            connection.execute(
                "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
            )
            return records

        foreign.statements = SimpleNamespace(rows=mutating_read)
        session._fact_components.read = foreign.read
        with self.assertRaises(TransactionScopeError):
            fact_readers.read_committed_revision(session, dialect="sqlite")
        phase.close()
        session, _ = self._clock_phase()
        original_statement = fact_readers.statement

        def mutating_statement(*args, **kwargs):
            self.reader.execute(
                "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
            )
            return original_statement(*args, **kwargs)

        with (
            patch.object(fact_readers, "statement", mutating_statement),
            self.assertRaises(TransactionScopeError),
        ):
            fact_readers.read_committed_revision(session, dialect="sqlite")

    def test_every_final_application_table_has_all_three_exact_triggers(self):
        tables = {
            row[0]
            for row in self.reader.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        } - {CLOCK_TABLE}
        triggers = {
            row[0]: row[1]
            for row in self.reader.execute(
                "SELECT name,sql FROM sqlite_schema WHERE type='trigger'"
            )
        }
        for table in tables:
            for action in ("INSERT", "UPDATE", "DELETE"):
                expected = trigger_sql(table, action)
                # Retain admitted migration bytes: closed table identifiers can
                # be quoted or unquoted, but every other byte of the body is exact.
                self.assertIn(
                    triggers.get(trigger_name(table, action)),
                    (expected, expected.replace(f'ON "{table}" ', f"ON {table} ", 1)),
                )

    def test_projection_only_update_delete_and_other_process_commit_advance(self):
        before = self.revision()
        self.writer.execute(
            "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
        )
        self.assertGreater(self.revision(), before)
        before = self.revision()
        self.writer.execute(
            "INSERT INTO native_stat_metrics VALUES('fixture.clock','Clock','items','integer')"
        )
        self.writer.execute("DELETE FROM native_stat_metrics WHERE metric_id='fixture.clock'")
        self.assertGreater(self.revision(), before)
        before = self.revision()
        code = (
            "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); "
            "c.execute(\"UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'\"); "
            "c.commit(); c.close()"
        )
        subprocess.run([sys.executable, "-c", code, str(self.path)], check=True, timeout=10)
        self.assertGreater(self.revision(), before)

    def test_uncommitted_and_savepoint_rollback_do_not_publish_revision(self):
        before = self.revision()
        local = self.writer.total_changes
        self.writer.execute("BEGIN IMMEDIATE")
        self.writer.execute("SAVEPOINT fixture")
        self.writer.execute(
            "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
        )
        self.assertGreater(self.revision(self.writer), before)
        self.assertEqual(self.revision(), before)
        self.writer.execute("ROLLBACK TO fixture")
        self.assertEqual(self.revision(self.writer), before)
        self.assertGreater(self.writer.total_changes, local)
        self.writer.execute("COMMIT")
        self.assertEqual(self.revision(), before)

    def test_runtime_clock_tampering_and_missing_or_overflowed_clock_fail_closed(self):
        self.writer.set_authorizer(runtime_authorizer)
        for sql in (
            f"UPDATE {CLOCK_TABLE} SET revision=0",
            f"DELETE FROM {CLOCK_TABLE}",
            f"INSERT OR REPLACE INTO {CLOCK_TABLE} VALUES(1,0)",
        ):
            with self.assertRaises(sqlite3.DatabaseError):
                self.writer.execute(sql)
        self.writer.execute(
            "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
        )
        self.writer.set_authorizer(None)
        self.writer.execute(f"UPDATE {CLOCK_TABLE} SET revision=?", (MAX_REVISION,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.writer.execute(
                "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
            )
        self.assertEqual(self.revision(), MAX_REVISION)
        self.writer.execute(f"DELETE FROM {CLOCK_TABLE}")
        with self.assertRaises(sqlite3.IntegrityError):
            self.writer.execute(
                "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
            )
        with self.assertRaises(TransactionScopeError):
            self.revision()

    def test_generated_record_tables_include_clock_in_exact_manifest(self):
        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import (
            record_schema_objects,
        )
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        layout = compile_record_layout(PLUGIN, record_declaration())
        objects = record_schema_objects(layout, declarations=(layout,))
        by_name = {item.name: item for item in objects}
        for table in (layout.root.name + "_id", *(t.name for t in layout.tables)):
            for action in ("INSERT", "UPDATE", "DELETE"):
                item = by_name[trigger_name(table, action)]
                self.assertEqual((item.kind, item.sql), ("trigger", trigger_sql(table, action)))
                self.assertEqual(
                    runtime_authorizer(
                        sqlite3.SQLITE_UPDATE, CLOCK_TABLE, "revision", "main", item.name
                    ),
                    sqlite3.SQLITE_OK,
                )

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
        from unittest.mock import patch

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
