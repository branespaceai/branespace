from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_BUSY_TIMEOUT_MS,
    DEFAULT_DB_FILENAME,
    MIGRATION_TABLE,
    Migration,
    MigrationError,
    applied_migrations,
    connect_database,
    database_path,
    initialize_database,
    run_migrations,
)


class DatabaseInitializationTests(unittest.TestCase):
    def test_initialize_database_creates_sqlite_file_with_pragmas(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            db_path = initialize_database(app_home)

            self.assertEqual(db_path, app_home / "data" / DEFAULT_DB_FILENAME)
            self.assertTrue(db_path.is_file())
            with closing(connect_database(db_path)) as connection:
                foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()[0]
                journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]

            self.assertEqual(foreign_keys, 1)
            self.assertEqual(journal_mode.lower(), "wal")

    def test_database_connection_sets_busy_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"

            with closing(connect_database(db_path)) as connection:
                busy_timeout = connection.execute("PRAGMA busy_timeout").fetchone()[0]

            self.assertEqual(busy_timeout, DATABASE_BUSY_TIMEOUT_MS)

    def test_initialize_database_creates_kernel_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                migrations = applied_migrations(connection)

            self.assertEqual(
                tables,
                {
                    MIGRATION_TABLE,
                    "branes",
                    "events",
                    "jobs",
                    "moves",
                    "relation_participants",
                    "relations",
                    "runs",
                    "settings",
                },
            )
            self.assertEqual(
                [migration.version for migration in migrations],
                ["0001", "0002", "0003", "0004", "0005", "0006", "0007"],
            )

    def test_relation_schema_supports_weighted_versioned_generic_targets(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                relation_columns = {
                    row["name"]: row
                    for row in connection.execute("PRAGMA table_info(relations)").fetchall()
                }
                participant_columns = {
                    row["name"]: row
                    for row in connection.execute(
                        "PRAGMA table_info(relation_participants)"
                    ).fetchall()
                }

            self.assertIn("weight", relation_columns)
            self.assertIn("schema_version", relation_columns)
            self.assertIn("target_type", participant_columns)
            self.assertIn("target_id", participant_columns)
            self.assertNotIn("brane_id", participant_columns)

    def test_initialize_database_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            initialize_database(app_home)
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                migrations = applied_migrations(connection)

            self.assertEqual(len(migrations), 7)
            self.assertEqual(
                [migration.version for migration in migrations],
                ["0001", "0002", "0003", "0004", "0005", "0006", "0007"],
            )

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
