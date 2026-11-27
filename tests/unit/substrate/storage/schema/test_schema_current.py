"""Maintenance-only current schema witness constraints and native inventory."""

import importlib
import json
import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from unittest.mock import patch

from branespace.data_layer.common.native_files import resources
from branespace.data_layer.common.transactions.fact_readers import installed_fact_components
from branespace.data_layer.common.transactions.fact_retention import SelectedFactRetention
from branespace.data_layer.common.transactions.schema_current import (
    compiled_manifest,
    installed_schema,
)
from branespace.data_layer.sqlite.database.manager import load_migrations
from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer


class InstalledStorageCodeTests(unittest.TestCase):
    def setUp(self):
        installed_fact_components.cache_clear()
        installed_schema.cache_clear()
        self.addCleanup(installed_fact_components.cache_clear)
        self.addCleanup(installed_schema.cache_clear)

    def test_all_adapters_reuse_installed_code_across_independent_selected_owners(self):
        for dialect in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            with self.subTest(dialect=dialect):
                module = "manager" if dialect == "sqlite" else "migrations"
                native = importlib.import_module(
                    f"branespace.data_layer.{dialect}.database.{module}"
                )
                first, second = SelectedFactRetention(), SelectedFactRetention()
                self.addCleanup(first.close)
                self.addCleanup(second.close)
                with patch.object(native, "load_migrations", wraps=native.load_migrations) as load:
                    one = first.components(
                        dialect, lambda dialect=dialect: installed_fact_components(dialect)
                    )
                    first.close()
                    two = second.components(
                        dialect, lambda dialect=dialect: installed_fact_components(dialect)
                    )
                    self.assertIs(one, two)
                    self.assertIs(two.manifest, installed_schema(dialect)[1])
                    self.assertEqual(load.call_count, 1)
        self.assertEqual(installed_schema.cache_info().currsize, 5)
        self.assertEqual(installed_fact_components.cache_info().currsize, 5)

    def test_explicit_migration_inputs_and_maintenance_loads_remain_fresh(self):
        from branespace.data_layer.sqlite.database import manager

        migrations, loaded_manifest = installed_schema("sqlite")
        changed = (
            *migrations[:-1],
            replace(migrations[-1], sql=migrations[-1].sql + "\n-- next build"),
        )
        with patch.object(manager, "load_migrations", return_value=changed) as load:
            self.assertIs(installed_schema("sqlite")[1], loaded_manifest)
            self.assertEqual(load.call_count, 0)
            self.assertNotEqual(compiled_manifest(manager.load_migrations()), loaded_manifest)
            self.assertEqual(load.call_count, 1)

    def test_failed_package_load_does_not_publish_a_cached_manifest(self):
        from branespace.data_layer.sqlite.database import manager

        with (
            patch.object(manager, "load_migrations", side_effect=ValueError("invalid package")),
            self.assertRaises(ValueError),
        ):
            installed_fact_components("sqlite")
        self.assertEqual(installed_schema.cache_info().currsize, 0)
        self.assertEqual(installed_fact_components.cache_info().currsize, 0)
        self.assertIs(installed_fact_components("sqlite").manifest, installed_schema("sqlite")[1])

    def test_native_mutation_guards_match_installed_migration_programs(self):
        for dialect in ("mysql", "sqlserver"):
            with self.subTest(dialect=dialect):
                native = importlib.import_module(f"branespace.data_layer.{dialect}.database")
                migrations = importlib.import_module(native.__name__ + ".migrations")
                tracking = importlib.import_module(native.__name__ + ".change_tracking")
                sources = {value.source for value in migrations.load_migrations()}
                self.assertIn("turn_projection_changes", tracking._SUBSTRATE_TABLES)
                self.assertFalse(set(tracking.change_tracking_statements()) - sources)

    def test_native_recovery_profiles_match_the_installed_migrations(self):
        for dialect in ("mysql", "oracle", "postgresql", "sqlserver"):
            with self.subTest(dialect=dialect):
                package = f"branespace.data_layer.{dialect}.database"
                migrations = importlib.import_module(package + ".migrations")
                profile = resources.files(package).joinpath("fingerprint_profile.json")
                expected = json.loads(profile.read_text(encoding="utf-8"))
                self.assertEqual(migrations.manifest_digest(), expected["migration_digest"])


class CurrentSchemaWitnessTests(unittest.TestCase):
    def connection(self):
        connection = sqlite3.connect(":memory:", isolation_level=None)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("CREATE TABLE events (id TEXT PRIMARY KEY)")
        migration = next(item for item in load_migrations() if item.name == "schema_current")
        connection.executescript(migration.sql)
        return connection

    def complete(self, connection):
        connection.execute("INSERT INTO events VALUES ('initialization'),('admission')")
        connection.execute(
            "UPDATE core_schema_current SET revision=1,complete=1,store_id='store',"
            "initialization_event_id='initialization',source_event_id='admission',"
            "migration_digest=?,migration_count=23,terminal_version='0023',terminal_checksum=?",
            ("a" * 64, "b" * 64),
        )

    def test_incomplete_seed_requires_all_coordinates_before_completion(self):
        with closing(self.connection()) as connection:
            self.assertEqual(
                connection.execute("SELECT * FROM core_schema_current").fetchone(),
                (1, 1, 0, 0, None, None, None, None, None, None, None),
            )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE core_schema_current SET complete=1")
            self.complete(connection)
            for coordinate in (
                "store_id",
                "initialization_event_id",
                "source_event_id",
                "migration_digest",
                "migration_count",
                "terminal_version",
                "terminal_checksum",
            ):
                with self.subTest(coordinate=coordinate), self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(f"UPDATE core_schema_current SET {coordinate}=NULL")

    def test_exact_canonical_events_and_closed_scalar_bounds_are_enforced(self):
        with closing(self.connection()) as connection:
            self.complete(connection)
            for statement in (
                "DELETE FROM events WHERE id='admission'",
                "UPDATE core_schema_current SET initialization_event_id='absent'",
                "UPDATE core_schema_current SET complete=2",
                "UPDATE core_schema_current SET format_version=2",
                "UPDATE core_schema_current SET revision=-1",
                "UPDATE core_schema_current SET revision=0.5",
                "UPDATE core_schema_current SET migration_count=0",
                "UPDATE core_schema_current SET migration_count=1.5",
                "UPDATE core_schema_current SET migration_digest='invalid'",
                "UPDATE core_schema_current SET terminal_checksum='INVALID'",
                "UPDATE core_schema_current SET terminal_version=''",
                "INSERT INTO core_schema_current(singleton,format_version,revision,complete) VALUES(2,1,0,0)",
            ):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(statement)

    def test_runtime_can_read_but_cannot_publish_or_invalidate_schema_witness(self):
        with closing(self.connection()) as connection:
            self.complete(connection)
            connection.set_authorizer(runtime_authorizer)
            self.assertEqual(
                connection.execute("SELECT complete FROM core_schema_current").fetchone()[0], 1
            )
            for statement in (
                "UPDATE core_schema_current SET complete=0",
                "UPDATE core_schema_current SET revision=revision+1",
                "DELETE FROM core_schema_current",
                "INSERT INTO core_schema_current(singleton,format_version,revision,complete) VALUES(1,1,0,0)",
            ):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.DatabaseError):
                    connection.execute(statement)

    def test_all_native_adapters_inventory_and_protect_the_witness(self):
        for dialect in ("postgresql", "oracle", "mysql", "sqlserver"):
            with self.subTest(dialect=dialect):
                migrations = importlib.import_module(
                    f"branespace.data_layer.{dialect}.database.migrations"
                )
                self.assertTrue(
                    any(
                        item.name.endswith("schema_current")
                        for item in migrations.load_migrations()
                    )
                )
                privileges = importlib.import_module(
                    f"branespace.data_layer.{dialect}.runtime.privileges"
                )
                table = "CORE_SCHEMA_CURRENT" if dialect == "oracle" else "core_schema_current"
                self.assertIn(table, privileges.CORE_PROTECTED_TABLES)
                if dialect != "postgresql":
                    connection = importlib.import_module(
                        f"branespace.data_layer.{dialect}.database.connection"
                    )
                    self.assertIn(table, connection._SUBSTRATE_TABLES)
                    self.assertLessEqual(
                        set(privileges.CORE_PROTECTED_TABLES), connection._SUBSTRATE_TABLES
                    )
