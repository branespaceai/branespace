"""Exact space lookup indexes exclude unrelated resource-participant growth."""

import importlib
import sqlite3
import unittest

from branespace.data_layer.sqlite.database.manager import load_migrations

_INDEX = "identity_space_participant_idx"
_PREDICATE = "target_type='brane' AND role='space' AND position=2"


class IdentityScopeIndexTests(unittest.TestCase):
    def connection(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            "CREATE TABLE relation_participants (relation_id TEXT NOT NULL,position INTEGER,"
            "role TEXT,target_type TEXT,target_id TEXT,PRIMARY KEY(relation_id,position))"
        )
        connection.execute(
            "CREATE INDEX relation_participants_target_idx "
            "ON relation_participants(target_type,target_id)"
        )
        migration = next(item for item in load_migrations() if item.name == "identity_space_index")
        connection.executescript(migration.sql)
        return connection

    def test_every_adapter_admits_one_forward_index_and_keeps_prior_migrations(self):
        for dialect, version in (
            ("sqlite", "0024"),
            ("postgresql", "0019"),
            ("oracle", "0022"),
            ("mysql", "0023"),
            ("sqlserver", "0026"),
        ):
            with self.subTest(dialect=dialect):
                module = importlib.import_module(
                    "branespace.data_layer."
                    + dialect
                    + (".database.manager" if dialect == "sqlite" else ".database.migrations")
                )
                migrations = module.load_migrations()
                selected = tuple(
                    item for item in migrations if item.name.endswith("identity_space_index")
                )
                self.assertEqual(len(selected), 1)
                self.assertEqual(selected[0].version.split(".", 1)[0], version)
                prior = migrations[: migrations.index(selected[0])]
                self.assertTrue(any(item.name.endswith("schema_current") for item in prior))
                source = selected[0].sql if dialect == "sqlite" else selected[0].source
                self.assertEqual(source.count("CREATE INDEX " + _INDEX), 1)
                if dialect == "sqlserver":
                    self.assertIn("INCLUDE (relation_id)", source)
                    self.assertIn("ON relation_participants(target_id)", source)
                elif dialect in {"oracle", "mysql", "postgresql"}:
                    self.assertIn("CASE WHEN " + _PREDICATE + " THEN target_id END", source)
                    self.assertNotIn("CAST(", source)
                else:
                    self.assertIn("WHERE " + _PREDICATE, source)
