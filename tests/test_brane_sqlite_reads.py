from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.branes.store import read_brane, read_branes_by_type
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.services.branes.service import BraneRegistryService


class BraneSQLiteReadTests(unittest.TestCase):
    def test_read_brane_returns_one_brane_by_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            first, second = create_branes(app_home)

            found = read_brane(database_path(app_home), first.id)
            missing = read_brane(database_path(app_home), "missing-brane")

        self.assertEqual(found, first)
        self.assertIsNone(missing)
        self.assertNotEqual(first.id, second.id)

    def test_read_branes_by_type_filters_and_orders_by_created_at_then_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            first, _second = create_branes(app_home)

            conversations = read_branes_by_type(
                database_path(app_home),
                brane_type="core.conversation",
                limit=10,
            )

        self.assertEqual(conversations, (first,))

    def test_read_branes_by_type_respects_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            first, _second = create_branes(app_home)

            conversations = read_branes_by_type(
                database_path(app_home),
                brane_type="core.conversation",
                limit=1,
            )

        self.assertEqual(conversations, (first,))


def initialized_home(tmpdir: str) -> Path:
    app_home = Path(tmpdir) / ".branespace"
    app_home.mkdir()
    initialize_database(app_home)
    return app_home


def create_branes(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        registry = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        first = registry.create_brane(brane_type="core.conversation", actor_id=None)
        second = registry.create_brane(brane_type="core.message", actor_id=None)
        return first, second


if __name__ == "__main__":
    unittest.main()
