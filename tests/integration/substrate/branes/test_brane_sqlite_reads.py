from __future__ import annotations

import tempfile
import unittest
from contextlib import closing

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import (
    BraneReadError,
    read_brane,
    read_branes,
    read_branes_by_type,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.support.substrate.home import sqlite_schema_home


class BraneSQLiteReadTests(unittest.TestCase):
    def test_brane_read_helpers_translate_invalid_materialized_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = sqlite_schema_home(tmpdir)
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


if __name__ == "__main__":
    unittest.main()
