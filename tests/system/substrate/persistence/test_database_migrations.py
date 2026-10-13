from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.database import manager
from branespace.data_layer.sqlite.database.manager import (
    MIGRATION_TABLE,
    Migration,
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
    split_sql_statements,
)
from tests.system.substrate.migration_profiles.fixtures import (
    _DatabaseMigrationFixtures,
)


class MigrationStatementSplittingTests(unittest.TestCase):
    def test_long_statement_does_not_reparse_every_character(self):
        migration = Migration("0001", "long_text", "SELECT '" + "value " * 4_000 + "';")
        with patch.object(
            manager.sqlite3, "complete_statement", wraps=manager.sqlite3.complete_statement
        ) as parse:
            self.assertEqual(split_sql_statements(migration), (migration.sql,))
        self.assertLessEqual(parse.call_count, 2)

    def test_quoted_semicolons_comments_and_trigger_bodies_preserve_statements(self):
        migration = Migration(
            "0001",
            "delimiters",
            """
            -- A commented delimiter; must not end the next statement.
            CREATE TABLE "records;table" ([value;field] TEXT, `counter;field` INTEGER);
            CREATE TABLE observed (value TEXT);
            CREATE TRIGGER after_record AFTER INSERT ON "records;table" BEGIN
                /* A fake END; inside a comment cannot close the trigger. */
                INSERT INTO observed VALUES ('BEGIN; quoted ''text''; END;');
                UPDATE "records;table" SET `counter;field` = 1;
            END;
            INSERT INTO "records;table" VALUES ('source;value', 0);
            """,
        )
        self.assertEqual(len(split_sql_statements(migration)), 4)
        with (
            tempfile.TemporaryDirectory() as directory,
            closing(connect_database(Path(directory) / "delimiters.sqlite3")) as database,
        ):
            self.assertEqual(run_migrations(database, (migration,)), 1)
            self.assertEqual(
                tuple(database.execute('SELECT * FROM "records;table"').fetchone()),
                ("source;value", 1),
            )
            self.assertEqual(
                database.execute("SELECT value FROM observed").fetchone()[0],
                "BEGIN; quoted 'text'; END;",
            )

    def test_missing_terminator_and_unclosed_quote_or_comment_remain_incomplete(self):
        for sql in ("SELECT 1", "SELECT 'unfinished;", "SELECT 1 /* unfinished;"):
            with self.subTest(sql=sql), self.assertRaisesRegex(MigrationError, "incomplete SQL"):
                split_sql_statements(Migration("0001", "incomplete", sql))


class DatabaseMigrationTests(_DatabaseMigrationFixtures, unittest.TestCase):
    def test_migration_0008_home_upgrades_to_current_with_representative_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "upgrade.sqlite3"
            migrations = load_migrations()
            expected_versions = tuple(migration.version for migration in migrations)
            self.assertEqual(
                expected_versions[:8],
                tuple(f"{version:04d}" for version in range(1, 9)),
            )

            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, migrations[:7]), 7)
                self._insert_representative_0007_data(connection)
                self.assertEqual(run_migrations(connection, migrations[:8]), 1)
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT peer_target_type, peer_target_id FROM relation_adjacency "
                            "WHERE anchor_target_type = 'brane' "
                            "AND anchor_target_id = 'brane-floor'"
                        ).fetchone()
                    ),
                    ("job", "job-floor"),
                )

            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, migrations), len(migrations) - 8)
                self.assertEqual(
                    tuple(migration.version for migration in applied_migrations(connection)),
                    expected_versions,
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT event_type, payload_json FROM events WHERE id = 'event-floor'"
                        ).fetchone()
                    ),
                    ("release.upgrade.floor", '{"preserved":true}'),
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT brane_type, source_event_id FROM branes "
                            "WHERE id = 'brane-floor'"
                        ).fetchone()
                    ),
                    ("release.fixture", "event-floor"),
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT state, payload_json FROM jobs WHERE id = 'job-floor'"
                        ).fetchone()
                    ),
                    ("running", '{"preserved":true}'),
                )
                self.assertEqual(
                    connection.execute("SELECT state FROM runs WHERE id = 'run-floor'").fetchone()[
                        0
                    ],
                    "running",
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT move_type, state FROM moves WHERE id = 'move-floor'"
                        ).fetchone()
                    ),
                    ("release.fixture", "completed"),
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT profile_namespace, state FROM command_idempotency "
                            "WHERE idempotency_key = 'upgrade-floor-key'"
                        ).fetchone()
                    ),
                    ("", "in_progress"),
                )
                self.assertEqual(
                    tuple(
                        connection.execute(
                            "SELECT peer_target_type, peer_target_id FROM relation_adjacency "
                            "WHERE anchor_target_type = 'brane' "
                            "AND anchor_target_id = 'brane-floor'"
                        ).fetchone()
                    ),
                    ("job", "job-floor"),
                )
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

                with self.assertRaisesRegex(MigrationError, "unexpected migration 0009"):
                    run_migrations(connection, migrations[:8])

    def test_old_pre_squash_migration_history_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            retired_migration = Migration(
                version="9000",
                name="events",
                sql="SELECT 1;",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [retired_migration])
                with self.assertRaisesRegex(MigrationError, "unexpected migration 9000"):
                    run_migrations(connection, load_migrations())

                migrations = applied_migrations(connection)

            self.assertEqual([migration.version for migration in migrations], ["9000"])

    def test_migration_checksum_mismatch_fails_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="9999",
                name="custom",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY);",
            )
            changed = Migration(
                version="9999",
                name="custom",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY, value TEXT);",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [first])
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [changed])

    def test_migration_name_mismatch_fails_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="9999",
                name="custom",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY);",
            )
            renamed = Migration(
                version="9999",
                name="renamed",
                sql="CREATE TABLE custom_table (id INTEGER PRIMARY KEY);",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [first])
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [renamed])

    def test_migration_versions_must_be_zero_padded_digits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            migration = Migration(
                version="1",
                name="unpadded",
                sql="CREATE TABLE unpadded_table (id INTEGER PRIMARY KEY);",
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [migration])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                migrations = applied_migrations(connection)

            self.assertEqual(tables, {MIGRATION_TABLE})
            self.assertEqual(migrations, ())

    def test_migrations_are_applied_in_version_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="0001",
                name="first",
                sql="CREATE TABLE order_log (value TEXT NOT NULL);",
            )
            second = Migration(
                version="0002",
                name="second",
                sql="INSERT INTO order_log (value) VALUES ('second');",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [second, first])
                versions = [migration.version for migration in applied_migrations(connection)]
                values = [row[0] for row in connection.execute("SELECT value FROM order_log")]

            self.assertEqual(versions, ["0001", "0002"])
            self.assertEqual(values, ["second"])

    def test_migration_versions_sort_numerically_after_four_digits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            before_rollover = Migration(
                version="9999",
                name="before_rollover",
                sql="CREATE TABLE high_version_order_log (value TEXT NOT NULL);",
            )
            after_rollover = Migration(
                version="10000",
                name="after_rollover",
                sql="INSERT INTO high_version_order_log (value) VALUES ('after');",
            )

            with closing(connect_database(db_path)) as connection:
                run_migrations(connection, [after_rollover, before_rollover])
                versions = [migration.version for migration in applied_migrations(connection)]
                values = [
                    row[0] for row in connection.execute("SELECT value FROM high_version_order_log")
                ]

            self.assertEqual(versions, ["9999", "10000"])
            self.assertEqual(values, ["after"])

    def test_duplicate_migration_versions_fail_before_applying_anything(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            first = Migration(
                version="0001",
                name="first",
                sql="CREATE TABLE first_table (id INTEGER PRIMARY KEY);",
            )
            duplicate = Migration(
                version="0001",
                name="duplicate",
                sql="CREATE TABLE duplicate_table (id INTEGER PRIMARY KEY);",
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [first, duplicate])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                migrations = applied_migrations(connection)

            self.assertEqual(tables, {MIGRATION_TABLE})
            self.assertEqual(migrations, ())

    def test_failed_migration_rolls_back_schema_and_ledger_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            failing = Migration(
                version="0001",
                name="failing",
                sql="""
                CREATE TABLE should_not_survive (id INTEGER PRIMARY KEY);
                SELECT * FROM missing_table;
                """,
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [failing])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                migrations = applied_migrations(connection)

            self.assertEqual(tables, {MIGRATION_TABLE})
            self.assertEqual(migrations, ())

    def test_failed_later_migration_preserves_prefix_and_can_retry_exact_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "retry.sqlite3"
            first = Migration(
                version="0001",
                name="durable_prefix",
                sql=(
                    "CREATE TABLE durable_prefix (value TEXT NOT NULL); "
                    "INSERT INTO durable_prefix (value) VALUES ('preserved');"
                ),
            )
            failing_second = Migration(
                version="0002",
                name="retryable",
                sql=(
                    "CREATE TABLE retryable (value TEXT NOT NULL); "
                    "INSERT INTO missing_table (value) VALUES ('fail');"
                ),
            )
            corrected_second = Migration(
                version="0002",
                name="retryable",
                sql=(
                    "CREATE TABLE retryable (value TEXT NOT NULL); "
                    "INSERT INTO retryable (value) VALUES ('recovered');"
                ),
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, (first, failing_second))

                self.assertEqual(
                    tuple(migration.version for migration in applied_migrations(connection)),
                    ("0001",),
                )
                self.assertEqual(
                    connection.execute("SELECT value FROM durable_prefix").fetchone()[0],
                    "preserved",
                )
                self.assertIsNone(
                    connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'retryable'"
                    ).fetchone()
                )

                self.assertEqual(
                    run_migrations(connection, (first, corrected_second)),
                    1,
                )
                self.assertEqual(
                    tuple(migration.version for migration in applied_migrations(connection)),
                    ("0001", "0002"),
                )
                self.assertEqual(
                    connection.execute("SELECT value FROM retryable").fetchone()[0],
                    "recovered",
                )
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")

    def test_migration_sql_must_not_manage_transactions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"
            migration = Migration(
                version="0001",
                name="transaction_control",
                sql="BEGIN; CREATE TABLE unsafe_table (id INTEGER PRIMARY KEY); COMMIT;",
            )

            with closing(connect_database(db_path)) as connection:
                with self.assertRaises(MigrationError):
                    run_migrations(connection, [migration])

                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }

            self.assertEqual(tables, {MIGRATION_TABLE})


if __name__ == "__main__":
    unittest.main()
