from __future__ import annotations

import sqlite3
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
    load_migrations,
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
                ["0001", "0002", "0003", "0004", "0005", "0006", "0007", "0008"],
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

            self.assertEqual(len(migrations), 8)
            self.assertEqual(
                [migration.version for migration in migrations],
                ["0001", "0002", "0003", "0004", "0005", "0006", "0007", "0008"],
            )

    def test_core_schema_invariant_migration_preserves_existing_valid_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            with closing(connect_database(database_path(app_home))) as connection:
                run_migrations(connection, load_migrations()[:-1])
                event_id = seed_event(connection)
                seed_runtime_rows(connection)
                connection.execute(
                    """
                    INSERT INTO branes (id, brane_type, source_event_id)
                    VALUES (?, ?, ?), (?, ?, ?)
                    """,
                    (
                        "brane-1",
                        "core.message",
                        event_id,
                        "brane-2",
                        "core.artifact",
                        event_id,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO relations (
                        id,
                        relation_type,
                        source_event_id,
                        weight,
                        schema_version
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    ("relation-1", "derived_from", event_id, 0.5, 2),
                )
                connection.executemany(
                    """
                    INSERT INTO relation_participants (
                        relation_id,
                        position,
                        role,
                        target_type,
                        target_id
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        ("relation-1", 1, "source", "brane", "brane-1"),
                        ("relation-1", 2, "derived", "brane", "brane-2"),
                    ),
                )

                applied_count = run_migrations(connection, load_migrations())
                migrations = applied_migrations(connection)
                persisted_counts = {
                    table_name: connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[
                        0
                    ]
                    for table_name in (
                        "jobs",
                        "runs",
                        "moves",
                        "branes",
                        "relations",
                        "relation_participants",
                    )
                }
                relation = connection.execute(
                    """
                    SELECT weight, schema_version
                    FROM relations
                    WHERE id = ?
                    """,
                    ("relation-1",),
                ).fetchone()

            self.assertEqual(applied_count, 1)
            self.assertEqual(migrations[-1].version, "0008")
            self.assertEqual(
                persisted_counts,
                {
                    "jobs": 1,
                    "runs": 1,
                    "moves": 1,
                    "branes": 2,
                    "relations": 1,
                    "relation_participants": 2,
                },
            )
            self.assertEqual(relation["weight"], 0.5)
            self.assertEqual(relation["schema_version"], 2)

    def test_core_schema_invariant_migration_rejects_existing_invalid_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            with closing(connect_database(database_path(app_home))) as connection:
                run_migrations(connection, load_migrations()[:-1])
                event_id = seed_event(connection)
                connection.execute(
                    """
                    INSERT INTO branes (id, brane_type, source_event_id)
                    VALUES (?, ?, ?)
                    """,
                    ("invalid-brane", "   ", event_id),
                )

                with self.assertRaises(MigrationError):
                    run_migrations(connection, load_migrations())

                migrations = applied_migrations(connection)
                brane_count = connection.execute("SELECT COUNT(*) FROM branes").fetchone()[0]

            self.assertEqual(migrations[-1].version, "0007")
            self.assertNotIn("0008", [migration.version for migration in migrations])
            self.assertEqual(brane_count, 1)

    def test_brane_relation_schema_rejects_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                event_id = seed_event(connection)
                connection.execute(
                    """
                    INSERT INTO branes (id, brane_type, source_event_id)
                    VALUES (?, ?, ?)
                    """,
                    ("brane-1", "core.message", event_id),
                )
                connection.execute(
                    """
                    INSERT INTO relations (id, relation_type, source_event_id)
                    VALUES (?, ?, ?)
                    """,
                    ("relation-1", "derived_from", event_id),
                )

                invalid_writes = (
                    (
                        "brane id must not be null",
                        """
                        INSERT INTO branes (id, brane_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        (None, "core.message", event_id),
                    ),
                    (
                        "brane id must not be blank",
                        """
                        INSERT INTO branes (id, brane_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        ("   ", "core.message", event_id),
                    ),
                    (
                        "brane type must not be blank",
                        """
                        INSERT INTO branes (id, brane_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        ("brane-blank-type", "   ", event_id),
                    ),
                    (
                        "relation id must not be null",
                        """
                        INSERT INTO relations (id, relation_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        (None, "derived_from", event_id),
                    ),
                    (
                        "relation id must not be blank",
                        """
                        INSERT INTO relations (id, relation_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        ("   ", "derived_from", event_id),
                    ),
                    (
                        "relation type must not be blank",
                        """
                        INSERT INTO relations (id, relation_type, source_event_id)
                        VALUES (?, ?, ?)
                        """,
                        ("relation-blank-type", "   ", event_id),
                    ),
                    (
                        "participant role must not be blank",
                        """
                        INSERT INTO relation_participants (
                            relation_id,
                            position,
                            role,
                            target_type,
                            target_id
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        ("relation-1", 1, "   ", "brane", "brane-1"),
                    ),
                    (
                        "participant target type must be supported",
                        """
                        INSERT INTO relation_participants (
                            relation_id,
                            position,
                            role,
                            target_type,
                            target_id
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        ("relation-1", 1, "source", "unsupported", "target-1"),
                    ),
                    (
                        "participant target id must not be blank",
                        """
                        INSERT INTO relation_participants (
                            relation_id,
                            position,
                            role,
                            target_type,
                            target_id
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        ("relation-1", 1, "source", "event", "   "),
                    ),
                )

                for label, sql, parameters in invalid_writes:
                    with self.subTest(label=label), self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(sql, parameters)

    def test_runtime_schema_rejects_invalid_direct_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO jobs (id, job_type, state, payload_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    ("job-1", "user.request", "queued", "{}"),
                )
                connection.execute(
                    """
                    INSERT INTO runs (id, job_id, state)
                    VALUES (?, ?, ?)
                    """,
                    ("run-1", "job-1", "queued"),
                )

                invalid_writes = (
                    (
                        "job id must not be null",
                        """
                        INSERT INTO jobs (id, job_type, state, payload_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        (None, "user.request", "queued", "{}"),
                    ),
                    (
                        "job id must not be blank",
                        """
                        INSERT INTO jobs (id, job_type, state, payload_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        ("   ", "user.request", "queued", "{}"),
                    ),
                    (
                        "run id must not be null",
                        """
                        INSERT INTO runs (id, job_id, state)
                        VALUES (?, ?, ?)
                        """,
                        (None, "job-1", "queued"),
                    ),
                    (
                        "run id must not be blank",
                        """
                        INSERT INTO runs (id, job_id, state)
                        VALUES (?, ?, ?)
                        """,
                        ("   ", "job-1", "queued"),
                    ),
                    (
                        "move id must not be null",
                        """
                        INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (None, "run-1", 1, "capability.request", "pending", "{}"),
                    ),
                    (
                        "move id must not be blank",
                        """
                        INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        ("   ", "run-1", 1, "capability.request", "pending", "{}"),
                    ),
                )

                for label, sql, parameters in invalid_writes:
                    with self.subTest(label=label), self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(sql, parameters)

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


def seed_event(connection) -> str:
    connection.execute(
        """
        INSERT INTO events (id, event_type, source, payload_json)
        VALUES (?, ?, ?, ?)
        """,
        ("event-1", "kernel.test", "test", "{}"),
    )
    return "event-1"


def seed_runtime_rows(connection) -> None:
    connection.execute(
        """
        INSERT INTO jobs (id, job_type, state, payload_json)
        VALUES (?, ?, ?, ?)
        """,
        ("job-1", "user.request", "queued", "{}"),
    )
    connection.execute(
        """
        INSERT INTO runs (id, job_id, state)
        VALUES (?, ?, ?)
        """,
        ("run-1", "job-1", "queued"),
    )
    connection.execute(
        """
        INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        ("move-1", "run-1", 1, "capability.request", "pending", "{}"),
    )


if __name__ == "__main__":
    unittest.main()
