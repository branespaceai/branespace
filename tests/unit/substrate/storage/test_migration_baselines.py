"""One-time pre-release cutover: final schema, immutable baselines, forward-only growth."""

import hashlib
import importlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    Migration,
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


# Captured from the completed private-history schema before consolidation, not
# derived from the candidate SQL. Future schema changes update their own tests.
SCHEMA_DIGEST = "79b7eb72e0d87ecaa4df78e5f0103f981103f58706e0eec554a7b8409a2e72c9"
SEED_DIGEST = "7872702ef95ca6afc2d177f8fc07cf0d912462cc2323ee3df904505803d4eb10"
SEED_TABLES = (
    "plugin_domain_record_corpus_revision",
    "operational_failure_projection",
    "native_stat_metrics",
    "notification_projection",
)
BASELINES = {
    "sqlite": (12, "f0ec9cc2081c680fafd745c4a0a6a991e1609c38d071b9b62466b9b233187cf2"),
    "postgresql": (7, "b12fd2291295d9c919cbc2805e46d0496b91f2a9c0d0d710d8a2264c1ba796e6"),
    "oracle": (507, "c194c6cc5291dc37e0c2e9ed1aa91149d13218024b6437e830dc9a25a2007f5a"),
    "mysql": (819, "fb177ae1056d314b8df1e0c48b0d6134daab6830f67d68449956f6109276ab1a"),
    "sqlserver": (586, "ff330b54bde9e966e78f48ecc3f1b9dd50558d43b2732c33196254878e3a9012"),
}


class FreshBaselineTests(unittest.TestCase):
    def test_completed_sqlite_schema_and_seeds_match_pre_cutover_history(self):
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            migrations = load_migrations()[: BASELINES["sqlite"][0]]
            self.assertEqual(run_migrations(connection, migrations), len(migrations))
            schema = [
                dict(zip(("type", "name", "table", "sql"), row, strict=True))
                for row in connection.execute(
                    "SELECT type,name,tbl_name,sql FROM sqlite_schema "
                    "WHERE name NOT LIKE 'sqlite_%' AND name != 'kernel_migrations' ORDER BY type,name"
                )
            ]
            self.assertEqual(len(schema), 422)
            self.assertEqual(digest(schema), SCHEMA_DIGEST)
            seeds = {
                table: [
                    list(row)
                    for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid')
                ]
                for table in SEED_TABLES
            }
            self.assertEqual(digest(seeds), SEED_DIGEST)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(run_migrations(connection, migrations), 0)

    def test_baseline_bytes_are_frozen_and_future_steps_append(self):
        for engine, (count, expected) in BASELINES.items():
            with self.subTest(engine=engine):
                suffix = "manager" if engine == "sqlite" else "migrations"
                module = importlib.import_module(
                    f"branespace.data_layer.{engine}.database.{suffix}"
                )
                baseline = module.load_migrations()[:count]
                self.assertEqual(len(baseline), count)
                self.assertEqual(
                    digest([(m.version, m.name, m.checksum) for m in baseline]), expected
                )

    def test_forward_step_rolls_back_with_ledger_and_preserves_canonical_rows(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            closing(connect_database(Path(directory) / "core.sqlite3")) as connection,
        ):
            baseline = load_migrations()
            run_migrations(connection, baseline)
            connection.execute(
                "INSERT INTO events(id,event_type,source,payload_json) "
                "VALUES ('retained','fixture.event','fixture','{}')"
            )
            before = tuple(tuple(row) for row in connection.execute("SELECT * FROM events"))
            receipt = applied_migrations(connection)
            good = Migration(
                "9001",
                "future",
                "CREATE TABLE future_projection(id TEXT PRIMARY KEY REFERENCES events(id)); "
                "INSERT INTO future_projection SELECT id FROM events;",
            )
            bad = Migration(
                good.version, good.name, good.sql + " SELECT * FROM missing_future_probe;"
            )
            with self.assertRaises(MigrationError):
                run_migrations(connection, (*baseline, bad))
            self.assertIsNone(
                connection.execute(
                    "SELECT name FROM sqlite_schema WHERE name='future_projection'"
                ).fetchone()
            )
            self.assertEqual(applied_migrations(connection), receipt)
            self.assertEqual(
                tuple(tuple(row) for row in connection.execute("SELECT * FROM events")), before
            )
            self.assertEqual(run_migrations(connection, (*baseline, good)), 1)
            self.assertEqual(run_migrations(connection, (*baseline, good)), 0)
            self.assertEqual(
                connection.execute("SELECT id FROM future_projection").fetchone()[0], "retained"
            )
            self.assertEqual(
                tuple(tuple(row) for row in connection.execute("SELECT * FROM events")), before
            )

    def test_old_development_receipts_are_rejected_without_adoption_or_deletion(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            closing(connect_database(Path(directory) / "old.sqlite3")) as connection,
        ):
            old = Migration(
                "0001",
                "retired_development_history",
                "CREATE TABLE retained(value TEXT); INSERT INTO retained VALUES ('keep');",
            )
            run_migrations(connection, (old,))
            before = applied_migrations(connection)
            with self.assertRaises(MigrationError):
                run_migrations(connection, load_migrations())
            self.assertEqual(applied_migrations(connection), before)
            self.assertEqual(connection.execute("SELECT value FROM retained").fetchone()[0], "keep")
            self.assertIsNone(
                connection.execute("SELECT name FROM sqlite_schema WHERE name='events'").fetchone()
            )

    def test_native_resource_inventory_rejects_hidden_sql_before_loading(self):
        for engine in ("oracle", "mysql", "sqlserver"):
            module = importlib.import_module(f"branespace.data_layer.{engine}.database.migrations")
            for fault in ("root", "nested", "unknown"):
                with (
                    self.subTest(engine=engine, fault=fault),
                    tempfile.TemporaryDirectory() as directory,
                ):
                    root = Path(directory)
                    for source in module._SOURCES:
                        path = root / (source + ".sql")
                        path.parent.mkdir(exist_ok=True)
                        path.write_text("SELECT 1\n/\n")
                    extra = (
                        root
                        / {
                            "root": "unexpected.sql",
                            "nested": "baseline/nested/unexpected.sql",
                            "unknown": "other/unexpected.sql",
                        }[fault]
                    )
                    extra.parent.mkdir(parents=True, exist_ok=True)
                    extra.write_text("SELECT 2\n/\n")
                    with (
                        patch.object(module.resources, "files", return_value=root),
                        self.assertRaises(CoreStorageUnavailable),
                    ):
                        module.load_migrations()
