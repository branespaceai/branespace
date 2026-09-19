from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PLUGIN_DATABASE_FILENAME,
    PLUGIN_MIGRATION_TABLE,
    PluginMigration,
    PluginMigrationError,
    applied_plugin_migrations,
    connect_plugin_database,
    load_plugin_migrations,
    plugin_database_path,
    run_plugin_migrations,
)


class PluginOwnedMigrationSQLiteTests(unittest.TestCase):
    def test_plugin_database_path_is_scoped_under_home_and_does_not_create_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            path = plugin_database_path(app_home, plugin_id="ai.branespace.fixture")

            self.assertEqual(
                path,
                app_home.resolve()
                / "data"
                / "plugins"
                / "ai.branespace.fixture"
                / PLUGIN_DATABASE_FILENAME,
            )
            self.assertFalse(path.exists())
            self.assertFalse(path.parent.exists())

    def test_plugin_database_path_rejects_non_canonical_plugin_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaises(ValueError):
                plugin_database_path(app_home, plugin_id="../kernel")

    def test_plugin_database_connection_uses_delete_journal_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_db_path = plugin_database_path(app_home, plugin_id="ai.branespace.fixture")

            with closing(connect_plugin_database(plugin_db_path)) as connection:
                journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]

            self.assertEqual(journal_mode.lower(), "delete")

    def test_plugin_database_connection_rejects_noncanonical_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture",
            )
            noncanonical = (
                plugin_db_path.parent / ".." / "ai.branespace.fixture" / PLUGIN_DATABASE_FILENAME
            )

            with self.assertRaisesRegex(PluginMigrationError, "canonical"):
                connect_plugin_database(noncanonical)

            self.assertFalse(plugin_db_path.exists())

    def test_plugin_database_connection_rejects_cross_plugin_symlinks_and_hardlinks(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            first_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.first",
            )
            second_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.second",
            )
            with closing(connect_plugin_database(second_path)):
                pass
            first_path.parent.mkdir(parents=True)
            first_path.symlink_to(second_path)

            with self.assertRaisesRegex(PluginMigrationError, "symbolic link"):
                connect_plugin_database(first_path)

            first_path.unlink()
            os.link(second_path, first_path)
            with self.assertRaisesRegex(PluginMigrationError, "hard links"):
                connect_plugin_database(first_path)

    def test_plugin_database_connection_converts_closed_wal_without_data_loss(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_db_path = plugin_database_path(app_home, plugin_id="ai.branespace.fixture")
            plugin_db_path.parent.mkdir(parents=True)
            with closing(sqlite3.connect(plugin_db_path, isolation_level=None)) as connection:
                journal_mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
                connection.execute("CREATE TABLE records (value TEXT NOT NULL)")
                connection.execute("INSERT INTO records (value) VALUES ('preserved')")

            self.assertEqual(journal_mode.lower(), "wal")

            with closing(connect_plugin_database(plugin_db_path)) as connection:
                converted_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
                rows = connection.execute("SELECT value FROM records").fetchall()

            self.assertEqual(converted_mode.lower(), "delete")
            self.assertEqual([row["value"] for row in rows], ["preserved"])
            self.assertFalse(Path(f"{plugin_db_path}-wal").exists())
            self.assertFalse(Path(f"{plugin_db_path}-shm").exists())

    def test_plugin_migrations_create_plugin_database_and_ledger_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_db_path = plugin_database_path(app_home, plugin_id="ai.branespace.fixture")

            with closing(connect_plugin_database(plugin_db_path)) as connection:
                applied_count = run_plugin_migrations(
                    connection,
                    plugin_id="ai.branespace.fixture",
                    plugin_version="1.0.0",
                    manifest_digest="sha256:fixture",
                    migrations=(
                        PluginMigration(
                            migration_path="migrations/0001_init.sql",
                            sql="""
                            CREATE TABLE plugin_notes (
                                id TEXT PRIMARY KEY,
                                body TEXT NOT NULL
                            );
                            """,
                        ),
                    ),
                )
                tables = sqlite_tables(connection)
                migrations = applied_plugin_migrations(connection)

            self.assertEqual(applied_count, 1)
            self.assertTrue(plugin_db_path.is_file())
            self.assertFalse(database_path(app_home).exists())
            self.assertEqual(tables, {PLUGIN_MIGRATION_TABLE, "plugin_notes"})
            self.assertEqual(len(migrations), 1)
            self.assertEqual(migrations[0].migration_path, "migrations/0001_init.sql")
            self.assertEqual(migrations[0].plugin_id, "ai.branespace.fixture")
            self.assertEqual(migrations[0].plugin_version, "1.0.0")
            self.assertEqual(migrations[0].manifest_digest, "sha256:fixture")

    def test_plugin_migrations_are_idempotent_and_reject_checksum_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_db_path = plugin_database_path(app_home, plugin_id="ai.branespace.fixture")
            migration = PluginMigration(
                migration_path="migrations/0001_init.sql",
                sql="CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);",
            )

            with closing(connect_plugin_database(plugin_db_path)) as connection:
                first_count = run_plugin_migrations(
                    connection,
                    plugin_id="ai.branespace.fixture",
                    plugin_version="1.0.0",
                    manifest_digest="sha256:first",
                    migrations=(migration,),
                )
                second_count = run_plugin_migrations(
                    connection,
                    plugin_id="ai.branespace.fixture",
                    plugin_version="2.0.0",
                    manifest_digest="sha256:second-release",
                    migrations=(migration,),
                )
                with self.assertRaisesRegex(PluginMigrationError, "checksum mismatch"):
                    run_plugin_migrations(
                        connection,
                        plugin_id="ai.branespace.fixture",
                        plugin_version="1.0.1",
                        manifest_digest="sha256:changed",
                        migrations=(
                            PluginMigration(
                                migration_path="migrations/0001_init.sql",
                                sql="CREATE TABLE changed_table (id TEXT PRIMARY KEY);",
                            ),
                        ),
                    )
                tables = sqlite_tables(connection)
                migrations = applied_plugin_migrations(connection)

            self.assertEqual(first_count, 1)
            self.assertEqual(second_count, 0)
            self.assertEqual(tables, {PLUGIN_MIGRATION_TABLE, "plugin_notes"})
            self.assertEqual(len(migrations), 1)

    def test_appended_plugin_release_preserves_rows_and_old_release_rejects_new_ledger(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture",
            )
            first = PluginMigration(
                migration_path="migrations/0001_init.sql",
                sql="CREATE TABLE plugin_notes (id TEXT PRIMARY KEY, body TEXT NOT NULL);",
            )
            second = PluginMigration(
                migration_path="migrations/0002_metadata.sql",
                sql="CREATE TABLE plugin_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);",
            )

            with closing(connect_plugin_database(plugin_db_path)) as connection:
                self.assertEqual(
                    run_plugin_migrations(
                        connection,
                        plugin_id="ai.branespace.fixture",
                        plugin_version="1.0.0",
                        manifest_digest="sha256:v1",
                        migrations=(first,),
                    ),
                    1,
                )
                connection.execute(
                    "INSERT INTO plugin_notes (id, body) VALUES ('preserved', 'private row')"
                )

                self.assertEqual(
                    run_plugin_migrations(
                        connection,
                        plugin_id="ai.branespace.fixture",
                        plugin_version="2.0.0",
                        manifest_digest="sha256:v2",
                        migrations=(first, second),
                    ),
                    1,
                )
                self.assertEqual(
                    tuple(connection.execute("SELECT id, body FROM plugin_notes").fetchone()),
                    ("preserved", "private row"),
                )
                self.assertEqual(
                    tuple(
                        migration.migration_path
                        for migration in applied_plugin_migrations(connection)
                    ),
                    ("migrations/0001_init.sql", "migrations/0002_metadata.sql"),
                )

                with self.assertRaisesRegex(
                    PluginMigrationError,
                    "longer than the declared migration history",
                ):
                    run_plugin_migrations(
                        connection,
                        plugin_id="ai.branespace.fixture",
                        plugin_version="1.0.0",
                        manifest_digest="sha256:v1",
                        migrations=(first,),
                    )

                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_plugin_migration_ledger_rejects_cross_plugin_owner(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_db_path = plugin_database_path(app_home, plugin_id="ai.branespace.fixture")
            migration = PluginMigration(
                migration_path="migrations/0001_init.sql",
                sql="CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);",
            )

            with closing(connect_plugin_database(plugin_db_path)) as connection:
                run_plugin_migrations(
                    connection,
                    plugin_id="ai.branespace.other",
                    plugin_version="1.0.0",
                    manifest_digest="sha256:other",
                    migrations=(migration,),
                )

                with self.assertRaisesRegex(PluginMigrationError, "owner mismatch"):
                    run_plugin_migrations(
                        connection,
                        plugin_id="ai.branespace.fixture",
                        plugin_version="1.0.0",
                        manifest_digest="sha256:fixture",
                        migrations=(migration,),
                    )

    def test_plugin_migration_ledger_must_be_contiguous_ordered_declared_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_db_path = plugin_database_path(app_home, plugin_id="ai.branespace.fixture")
            first = PluginMigration(
                migration_path="migrations/0001_first.sql",
                sql="CREATE TABLE first_table (id TEXT PRIMARY KEY);",
            )
            second = PluginMigration(
                migration_path="migrations/0002_second.sql",
                sql="CREATE TABLE second_table (id TEXT PRIMARY KEY);",
            )

            with closing(connect_plugin_database(plugin_db_path)) as connection:
                run_plugin_migrations(
                    connection,
                    plugin_id="ai.branespace.fixture",
                    plugin_version="1.0.0",
                    manifest_digest="sha256:fixture",
                    migrations=(second, first),
                )
                with self.assertRaisesRegex(PluginMigrationError, "exact ordered prefix"):
                    run_plugin_migrations(
                        connection,
                        plugin_id="ai.branespace.fixture",
                        plugin_version="2.0.0",
                        manifest_digest="sha256:next",
                        migrations=(first, second),
                    )

                connection.execute(f"DELETE FROM {PLUGIN_MIGRATION_TABLE} WHERE sequence = 1")
                with self.assertRaisesRegex(PluginMigrationError, "contiguous"):
                    run_plugin_migrations(
                        connection,
                        plugin_id="ai.branespace.fixture",
                        plugin_version="1.0.0",
                        manifest_digest="sha256:fixture",
                        migrations=(first,),
                    )

    def test_failed_plugin_migration_rolls_back_schema_and_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_db_path = plugin_database_path(app_home, plugin_id="ai.branespace.fixture")

            with closing(connect_plugin_database(plugin_db_path)) as connection:
                with self.assertRaisesRegex(PluginMigrationError, "failed"):
                    run_plugin_migrations(
                        connection,
                        plugin_id="ai.branespace.fixture",
                        plugin_version="1.0.0",
                        manifest_digest="sha256:fixture",
                        migrations=(
                            PluginMigration(
                                migration_path="migrations/0001_init.sql",
                                sql="""
                                CREATE TABLE plugin_partial (id TEXT PRIMARY KEY);
                                INSERT INTO missing_table (id) VALUES ('x');
                                """,
                            ),
                        ),
                    )
                tables = sqlite_tables(connection)
                migrations = applied_plugin_migrations(connection)

            self.assertEqual(tables, {PLUGIN_MIGRATION_TABLE})
            self.assertEqual(migrations, ())

    def test_plugin_migrations_reject_unsafe_sql(self) -> None:
        unsafe_cases = {
            "BEGIN;": "must not manage transactions",
            "ATTACH DATABASE 'other.sqlite3' AS other;": "must not attach databases",
            "DETACH DATABASE other;": "must not detach databases",
            "PRAGMA journal_mode = DELETE;": "must not execute pragmas",
            "SELECT load_extension('extension');": "must not load extensions",
            f"DROP TABLE {PLUGIN_MIGRATION_TABLE};": "must not access the plugin migration ledger",
            f"INSERT INTO {PLUGIN_MIGRATION_TABLE} (migration_path) VALUES ('x');": (
                "must not access the plugin migration ledger"
            ),
        }

        for sql, error_pattern in unsafe_cases.items():
            with self.subTest(sql=sql), tempfile.TemporaryDirectory() as tmpdir:
                app_home = ensure_home(Path(tmpdir) / ".branespace")
                plugin_db_path = plugin_database_path(
                    app_home,
                    plugin_id="ai.branespace.fixture",
                )
                with closing(connect_plugin_database(plugin_db_path)) as connection:
                    with self.assertRaisesRegex(PluginMigrationError, error_pattern):
                        run_plugin_migrations(
                            connection,
                            plugin_id="ai.branespace.fixture",
                            plugin_version="1.0.0",
                            manifest_digest="sha256:fixture",
                            migrations=(
                                PluginMigration(
                                    migration_path="migrations/0001_init.sql",
                                    sql=sql,
                                ),
                            ),
                        )
                    self.assertEqual(sqlite_tables(connection), {PLUGIN_MIGRATION_TABLE})
                    self.assertEqual(applied_plugin_migrations(connection), ())

    def test_load_plugin_migrations_reads_declared_contained_sql_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_root = Path(tmpdir) / "fixture_plugin"
            migrations_dir = plugin_root / "migrations"
            migrations_dir.mkdir(parents=True)
            migration_file = migrations_dir / "0001_init.sql"
            migration_file.write_text("CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);")

            migrations = load_plugin_migrations(
                plugin_root=plugin_root,
                migration_paths=("migrations/0001_init.sql",),
            )

            self.assertEqual(
                migrations,
                (
                    PluginMigration(
                        migration_path="migrations/0001_init.sql",
                        sql="CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);",
                    ),
                ),
            )

    def test_load_plugin_migrations_rejects_missing_or_escaped_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_root = Path(tmpdir) / "fixture_plugin"
            plugin_root.mkdir()

            with self.assertRaisesRegex(PluginMigrationError, "missing"):
                load_plugin_migrations(
                    plugin_root=plugin_root,
                    migration_paths=("migrations/0001_init.sql",),
                )

            with self.assertRaises(ValueError):
                load_plugin_migrations(
                    plugin_root=plugin_root,
                    migration_paths=("../outside.sql",),
                )


def sqlite_tables(connection: sqlite3.Connection) -> set[str]:
    return {
        row["name"]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
