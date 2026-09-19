from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.branes.store import (
    BraneReadError,
    SQLiteBraneStore,
    read_brane,
    read_branes,
    read_branes_by_type,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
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
            later, ignored, earlier_b, earlier_a = create_ordered_branes(app_home)

            conversations = read_branes_by_type(
                database_path(app_home),
                brane_type="core.conversation",
                limit=10,
            )

        self.assertEqual(conversations, (earlier_a, earlier_b, later))
        self.assertNotIn(ignored, conversations)

    def test_read_branes_by_type_respects_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            later, _ignored, earlier_b, earlier_a = create_ordered_branes(app_home)

            conversations = read_branes_by_type(
                database_path(app_home),
                brane_type="core.conversation",
                limit=2,
            )

        self.assertEqual(conversations, (earlier_a, earlier_b))
        self.assertNotIn(later, conversations)

    def test_brane_read_helpers_translate_invalid_materialized_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            invalid_brane_id = "\tinvalid-brane"
            with closing(connect_database(database_path(app_home))) as connection:
                source_event = SQLiteEventStore(connection).append(
                    event_type="kernel.invalid.brane.source",
                    actor_id="system",
                    source="test",
                    payload={},
                )
                connection.execute(
                    """
                    INSERT INTO branes (id, brane_type, source_event_id)
                    VALUES (?, ?, ?)
                    """,
                    (invalid_brane_id, "core.conversation", source_event.id),
                )

            reads = (
                lambda: read_branes(database_path(app_home), limit=10),
                lambda: read_brane(database_path(app_home), invalid_brane_id),
                lambda: read_branes_by_type(
                    database_path(app_home),
                    brane_type="core.conversation",
                    limit=10,
                ),
            )
            for read in reads:
                with (
                    self.subTest(read=read),
                    self.assertRaisesRegex(
                        BraneReadError,
                        "brane registry contains invalid data",
                    ),
                ):
                    read()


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


def create_ordered_branes(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        registry = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        with patch(
            "branespace.kernel.services.branes.service.new_id",
            side_effect=(
                "conversation-later",
                "message-ignored",
                "conversation-earlier-b",
                "conversation-earlier-a",
            ),
        ):
            later = registry.create_brane(brane_type="core.conversation", actor_id=None)
            ignored = registry.create_brane(brane_type="core.message", actor_id=None)
            earlier_b = registry.create_brane(brane_type="core.conversation", actor_id=None)
            earlier_a = registry.create_brane(brane_type="core.conversation", actor_id=None)

        connection.execute(
            "UPDATE branes SET created_at = ? WHERE id = ?",
            ("2026-07-05T10:00:00.000Z", later.id),
        )
        connection.execute(
            "UPDATE branes SET created_at = ? WHERE id = ?",
            ("2026-07-05T10:00:00.000Z", ignored.id),
        )
        connection.execute(
            "UPDATE branes SET created_at = ? WHERE id = ?",
            ("2026-07-05T09:00:00.000Z", earlier_b.id),
        )
        connection.execute(
            "UPDATE branes SET created_at = ? WHERE id = ?",
            ("2026-07-05T09:00:00.000Z", earlier_a.id),
        )
        connection.commit()

    return (
        read_brane(database_path(app_home), later.id),
        read_brane(database_path(app_home), ignored.id),
        read_brane(database_path(app_home), earlier_b.id),
        read_brane(database_path(app_home), earlier_a.id),
    )


if __name__ == "__main__":
    unittest.main()
