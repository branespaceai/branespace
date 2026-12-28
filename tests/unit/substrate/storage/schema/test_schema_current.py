"""Maintenance-only current schema witness constraints and native inventory."""

import importlib
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.data_layer.common.native_files import resources
from branespace.data_layer.common.transactions.fact_readers import installed_fact_components
from branespace.data_layer.common.transactions.fact_retention import SelectedFactRetention
from branespace.data_layer.common.transactions.schema_current import (
    compiled_manifest,
    installed_schema,
)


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
