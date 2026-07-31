from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    MIGRATION_TABLE,
    Migration,
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
)


class DatabaseMigrationTests(unittest.TestCase):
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
