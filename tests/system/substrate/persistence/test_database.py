from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_BUSY_TIMEOUT_MS,
    DEFAULT_DB_FILENAME,
    MIGRATION_TABLE,
    DatabaseSessionError,
    MigrationError,
    SQLiteDatabaseSessionFactory,
    applied_migrations,
    configure_writable_database_connection,
    connect_database,
    connect_existing_database,
    connect_readonly_database,
    initialize_database,
    load_migrations,
    run_migrations,
)


class DatabaseInitializationTests(unittest.TestCase):
    def test_session_factory_translates_open_and_use_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "session.sqlite3"
            sessions = SQLiteDatabaseSessionFactory(db_path)

            with self.assertRaises(DatabaseSessionError), sessions.existing():
                self.fail("a missing database must not yield a session")

            with closing(connect_database(db_path)) as connection:
                connection.execute("CREATE TABLE records (value TEXT NOT NULL)")
            with self.assertRaises(DatabaseSessionError), sessions.readonly() as connection:
                connection.execute("SELECT value FROM missing_records").fetchall()

    def test_session_factory_closes_the_owned_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "session.sqlite3"
            with closing(connect_database(db_path)):
                pass
            sessions = SQLiteDatabaseSessionFactory(db_path)

            with sessions.readonly() as connection:
                connection.execute("SELECT 1").fetchone()

            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1").fetchone()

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
            self.assertEqual(journal_mode.lower(), "delete")

    def test_database_connection_sets_busy_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.sqlite3"

            with closing(connect_database(db_path)) as connection:
                busy_timeout = connection.execute("PRAGMA busy_timeout").fetchone()[0]

            self.assertEqual(busy_timeout, DATABASE_BUSY_TIMEOUT_MS)

    def test_connect_existing_database_does_not_create_missing_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "missing.sqlite3"

            with self.assertRaises(sqlite3.Error):
                connect_existing_database(db_path)

            self.assertFalse(db_path.exists())

    def test_connect_existing_database_converts_recoverable_wal_without_data_loss(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "existing.sqlite3"
            wal_writer = (
                "import os, sqlite3, sys\n"
                "connection = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
                "connection.execute('PRAGMA journal_mode = WAL')\n"
                "connection.execute('PRAGMA wal_autocheckpoint = 0')\n"
                "connection.execute('CREATE TABLE records (value TEXT NOT NULL)')\n"
                "connection.execute(\"INSERT INTO records (value) VALUES ('preserved')\")\n"
                "os._exit(0)\n"
            )
            subprocess.run(
                [sys.executable, "-c", wal_writer, str(db_path)],
                check=True,
            )

            self.assertTrue(Path(f"{db_path}-wal").exists())
            self.assertTrue(Path(f"{db_path}-shm").exists())

            with closing(connect_existing_database(db_path)) as connection:
                converted_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
                rows = connection.execute("SELECT value FROM records").fetchall()

            self.assertEqual(converted_mode.lower(), "delete")
            self.assertEqual([row["value"] for row in rows], ["preserved"])
            self.assertFalse(Path(f"{db_path}-wal").exists())
            self.assertFalse(Path(f"{db_path}-shm").exists())

    def test_connect_database_fails_closed_when_wal_transition_is_locked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "locked.sqlite3"
            with closing(sqlite3.connect(db_path, isolation_level=None)) as writer:
                writer.execute("PRAGMA journal_mode = WAL")
                writer.execute("CREATE TABLE records (value TEXT NOT NULL)")
                writer.execute("INSERT INTO records (value) VALUES ('committed')")
                writer.execute("BEGIN IMMEDIATE")
                writer.execute("INSERT INTO records (value) VALUES ('uncommitted')")

                with (
                    patch(
                        "branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS",
                        20,
                    ),
                    self.assertRaisesRegex(sqlite3.OperationalError, "locked"),
                ):
                    connect_database(db_path)

                writer.execute("ROLLBACK")

            with closing(connect_database(db_path)) as connection:
                journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
                rows = connection.execute("SELECT value FROM records").fetchall()

            self.assertEqual(journal_mode.lower(), "delete")
            self.assertEqual([row["value"] for row in rows], ["committed"])

    def test_readonly_database_connection_uses_sqlite_locking(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "readonly.sqlite3"
            with closing(connect_database(db_path)) as connection:
                connection.execute("CREATE TABLE records (value TEXT NOT NULL)")

            sqlite_connect = sqlite3.connect
            with (
                patch(
                    "branespace.data_layer.sqlite.database.manager.sqlite3.connect",
                    wraps=sqlite_connect,
                ) as connect,
                closing(connect_readonly_database(db_path)) as connection,
            ):
                connection.execute("SELECT value FROM records").fetchall()
                busy_timeout = connection.execute("PRAGMA busy_timeout").fetchone()[0]

            uri = connect.call_args.args[0]
            self.assertEqual(uri, f"{db_path.resolve().as_uri()}?mode=ro")
            self.assertNotIn("immutable=1", uri)
            self.assertEqual(busy_timeout, DATABASE_BUSY_TIMEOUT_MS)

    def test_readonly_database_connection_honors_exclusive_writer_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "locked-read.sqlite3"
            with closing(connect_database(db_path)) as writer:
                writer.execute("CREATE TABLE records (value TEXT NOT NULL)")
                writer.execute("INSERT INTO records (value) VALUES ('committed')")
                writer.execute("BEGIN EXCLUSIVE")
                writer.execute("INSERT INTO records (value) VALUES ('uncommitted')")

                with (
                    patch(
                        "branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS",
                        20,
                    ),
                    closing(connect_readonly_database(db_path)) as reader,
                    self.assertRaisesRegex(
                        sqlite3.OperationalError,
                        "locked",
                    ),
                ):
                    reader.execute("SELECT value FROM records").fetchall()

                writer.execute("ROLLBACK")

            with closing(connect_readonly_database(db_path)) as reader:
                rows = reader.execute("SELECT value FROM records").fetchall()

            self.assertEqual([row["value"] for row in rows], ["committed"])

    def test_writable_configuration_rejects_unexpected_journal_mode(self) -> None:
        connection = Mock(spec=sqlite3.Connection)
        busy_timeout_result = Mock()
        foreign_keys_result = Mock()
        journal_mode_result = Mock()
        journal_mode_result.fetchone.return_value = ("wal",)
        connection.execute.side_effect = (
            busy_timeout_result,
            foreign_keys_result,
            journal_mode_result,
        )

        with self.assertRaisesRegex(
            sqlite3.DatabaseError,
            "required journal mode DELETE.*reported 'WAL'",
        ):
            configure_writable_database_connection(connection)


class MigrationResourceTests(unittest.TestCase):
    def test_grouped_zip_resources_keep_global_order_and_restart_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with zipfile.ZipFile(root / "resources.zip", "w") as archive:
                archive.writestr(
                    "last_group/0001_create.sql", "CREATE TABLE order_log (value TEXT NOT NULL);"
                )
                archive.writestr("0002_middle.sql", "INSERT INTO order_log VALUES ('middle');")
                archive.writestr(
                    "first_group/nested/0003_last.sql", "INSERT INTO order_log VALUES ('last');"
                )
                archive.writestr("__init__.py", "raise RuntimeError('must remain inert')")
                archive.writestr("notes.sql/readme.txt", "not migration SQL")
                with patch(
                    "branespace.data_layer.sqlite.database.manager.resources.files",
                    return_value=zipfile.Path(archive),
                ):
                    migrations = load_migrations()

            self.assertEqual(
                [(migration.version, migration.name) for migration in migrations],
                [("0001", "create"), ("0002", "middle"), ("0003", "last")],
            )
            path = root / "database.sqlite3"
            with closing(connect_database(path)) as connection:
                self.assertEqual(run_migrations(connection, migrations), 3)
                history = applied_migrations(connection)
            with closing(connect_database(path)) as connection:
                self.assertEqual(run_migrations(connection, migrations), 0)
                self.assertEqual(applied_migrations(connection), history)
                self.assertEqual(
                    [row[0] for row in connection.execute("SELECT value FROM order_log")],
                    ["middle", "last"],
                )

    def test_duplicate_versions_across_groups_fail_before_application(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for group in ("first", "second"):
                target = root / group / f"0001_{group}.sql"
                target.parent.mkdir()
                target.write_text(f"CREATE TABLE {group}_table (id INTEGER PRIMARY KEY);")
            with patch(
                "branespace.data_layer.sqlite.database.manager.resources.files", return_value=root
            ):
                migrations = load_migrations()
            with closing(connect_database(root / "database.sqlite3")) as connection:
                with self.assertRaisesRegex(MigrationError, "Duplicate migration version: 0001"):
                    run_migrations(connection, migrations)
                self.assertEqual(applied_migrations(connection), ())
                self.assertEqual(
                    {
                        row[0]
                        for row in connection.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        )
                    },
                    {MIGRATION_TABLE},
                )


if __name__ == "__main__":
    unittest.main()
