from __future__ import annotations

import sqlite3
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
    def test_migration_0008_home_upgrades_to_current_with_representative_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "upgrade.sqlite3"
            migrations = load_migrations()
            self.assertEqual(
                tuple(migration.version for migration in migrations),
                tuple(f"{version:04d}" for version in range(1, 15)),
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
                self.assertEqual(run_migrations(connection, migrations), 6)
                self.assertEqual(
                    tuple(migration.version for migration in applied_migrations(connection)),
                    tuple(f"{version:04d}" for version in range(1, 15)),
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

    @staticmethod
    def _insert_representative_0007_data(connection: sqlite3.Connection) -> None:
        timestamp = "2026-08-06T10:00:00.000Z"
        digest = "sha256:" + ("a" * 64)
        connection.execute(
            """
            INSERT INTO events (
                sequence, id, event_type, actor_id, source, payload_json, created_at
            ) VALUES (1, 'event-floor', 'release.upgrade.floor', 'operator',
                      'release-test', '{"preserved":true}', ?)
            """,
            (timestamp,),
        )
        connection.execute(
            "INSERT INTO settings (scope_type, scope_id, key, value_json) "
            "VALUES ('node', 'local', 'release.floor', ?)",
            ('{"preserved":true}',),
        )
        connection.execute(
            "INSERT INTO jobs (id, job_type, state, payload_json) "
            "VALUES ('job-floor', 'release.fixture', 'running', ?)",
            ('{"preserved":true}',),
        )
        connection.execute(
            "INSERT INTO runs (id, job_id, state) VALUES ('run-floor', 'job-floor', 'running')"
        )
        connection.execute(
            "INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json) "
            "VALUES ('move-floor', 'run-floor', 1, 'release.fixture', 'completed', '{}')"
        )
        connection.execute(
            "INSERT INTO branes (id, brane_type, source_event_id) "
            "VALUES ('brane-floor', 'release.fixture', 'event-floor')"
        )
        connection.execute(
            "INSERT INTO relations (id, relation_type, source_event_id) "
            "VALUES ('relation-floor', 'release.links', 'event-floor')"
        )
        connection.execute(
            "INSERT INTO relation_participants "
            "(relation_id, position, role, target_type, target_id) "
            "VALUES ('relation-floor', 1, 'subject', 'brane', 'brane-floor')"
        )
        connection.execute(
            "INSERT INTO relation_participants "
            "(relation_id, position, role, target_type, target_id) "
            "VALUES ('relation-floor', 2, 'job', 'job', 'job-floor')"
        )
        connection.execute(
            """
            INSERT INTO plugin_lifecycle (
                plugin_id, name, version, state, source_root, manifest_path,
                installed_at, updated_at
            ) VALUES (
                'ai.branespace.release.fixture', 'Release fixture', '0.0.8',
                'enabled', '/tmp/release-fixture', '/tmp/release-fixture/plugin.json', ?, ?
            )
            """,
            (timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO permission_grants (
                caller_plugin_id, capability_name, risk_class, granted_by,
                granted_at, status
            ) VALUES (
                'ai.branespace.release.fixture', 'release.probe', 'low',
                'operator', ?, 'active'
            )
            """,
            (timestamp,),
        )
        connection.execute(
            """
            INSERT INTO command_idempotency (
                command_name, command_origin, authority_scope, idempotency_key,
                request_digest, state, created_at, updated_at, expires_at
            ) VALUES (
                'release.upgrade', 'local.cli', 'release-floor',
                'upgrade-floor-key', ?, 'in_progress', ?, ?,
                '2026-08-07T10:00:00.000Z'
            )
            """,
            (digest, timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO connections (
                connection_id, display_name, connection_type_id,
                declaring_plugin_id, connection_type_digest, status,
                settings_json, secret_refs_json, created_at, updated_at
            ) VALUES (
                'conn_00000000000000000000000000000001', 'Release fixture',
                'release.fixture', 'ai.branespace.release.fixture', ?, 'active',
                '{"preserved":true}', '{}', ?, ?
            )
            """,
            (digest, timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO connection_defaults (connection_type_id, connection_id, set_at)
            VALUES (
                'release.fixture', 'conn_00000000000000000000000000000001', ?
            )
            """,
            (timestamp,),
        )
        connection.execute(
            """
            INSERT INTO scoped_permission_grants (
                caller_plugin_id, capability_name, risk_class,
                authority_scope_schema_id, authority_scope_json,
                authority_scope_digest, granted_by, granted_at, status
            ) VALUES (
                'ai.branespace.release.fixture', 'release.probe', 'low',
                'release.scope.v1', '{}', ?, 'operator', ?, 'active'
            )
            """,
            (digest, timestamp),
        )


if __name__ == "__main__":
    unittest.main()
