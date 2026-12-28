from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import (
    SQLiteEventStore,
    read_event_result_by_id,
    read_event_results_by_type_after,
    read_event_results_by_types_after,
    read_events_by_type,
    read_events_by_type_after,
    read_latest_event_sequence,
)
from branespace.kernel.domain.substrate.events import (
    Event,
)
from tests.support.substrate.home import sqlite_schema_home

INSERT_EVENT = """
    INSERT INTO events (id, event_type, actor_id, source, payload_json)
    VALUES (?, ?, ?, ?, ?)
"""


class EventRepositoryTests(unittest.TestCase):
    def test_read_events_by_type_empty_filter_does_not_open_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_path = Path(tmpdir) / "missing.sqlite3"

            events = read_events_by_type(missing_path, event_types=())

            self.assertEqual(events, ())
            self.assertFalse(missing_path.exists())

    def test_read_latest_event_sequence_returns_zero_for_empty_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = initialized_database_path(tmpdir)

            sequence = read_latest_event_sequence(db_path)

        self.assertEqual(sequence, 0)

    def test_read_events_by_type_after_filters_sequence_type_limit_and_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = initialized_database_path(tmpdir)
            with closing(connect_database(db_path)) as connection:
                repository = SQLiteEventStore(connection)
                _append_numbered_event(repository, "target", 1)
                _append_numbered_event(repository, "other", 2)
                _append_numbered_event(repository, "target", 3)
                _append_numbered_event(repository, "target", 4)
                _append_numbered_event(repository, "target", 5)

            events = read_events_by_type_after(
                db_path,
                event_type="target",
                after_sequence=1,
                limit=2,
            )

        self.assertEqual([event.payload["n"] for event in events], [3, 4])

    def test_read_event_results_by_type_after_returns_row_errors_without_aborting(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = initialized_database_path(tmpdir)
            invalid_event_id = "invalid-target-event"
            raw_payload_json = '{"token":"never-print-this"}'
            with closing(connect_database(db_path)) as connection:
                valid_event = _append_numbered_event(SQLiteEventStore(connection), "target", 1)
                connection.execute(
                    INSERT_EVENT,
                    (invalid_event_id, "target", None, "test", raw_payload_json),
                )
                invalid_row = connection.execute(
                    "SELECT sequence, created_at FROM events WHERE id = ?", (invalid_event_id,)
                ).fetchone()

            results = read_event_results_by_type_after(
                db_path,
                event_type="target",
                after_sequence=0,
                limit=10,
            )

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].event, valid_event)
        self.assertIsNone(results[0].error)
        self.assertIsNone(results[1].event)
        self.assertEqual(results[1].sequence, invalid_row["sequence"])
        self.assertEqual(results[1].event_id, invalid_event_id)
        self.assertEqual(results[1].created_at, invalid_row["created_at"])
        self.assertIn("payload must not contain raw secret values", results[1].error or "")
        self.assertLessEqual(len(results[1].error or ""), 200)
        self.assertNotIn("never-print-this", repr(results))
        self.assertNotIn("token", repr(results))
        self.assertNotIn(raw_payload_json, repr(results))

    def test_read_event_results_by_types_after_applies_after_sequence_and_limit(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = initialized_database_path(tmpdir)
            with closing(connect_database(db_path)) as connection:
                store = SQLiteEventStore(connection)
                first = _append_numbered_event(store, "target.a", 1)
                second = _append_numbered_event(store, "target.b", 2)
                third = _append_numbered_event(store, "target.a", 3)

            results = read_event_results_by_types_after(
                db_path,
                event_types=("target.a", "target.b"),
                after_sequence=first.sequence,
                limit=1,
            )

        self.assertEqual([result.event for result in results], [second])
        self.assertNotEqual(results[0].event, third)

    def test_read_event_results_by_types_after_empty_filter_does_not_open_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "missing.sqlite3"

            results = read_event_results_by_types_after(
                db_path,
                event_types=(),
                after_sequence=0,
                limit=1,
            )

            self.assertEqual(results, ())
            self.assertFalse(db_path.exists())

    def test_read_event_result_by_id_returns_bounded_error_for_invalid_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = initialized_database_path(tmpdir, directory="home")
            invalid_event_id = "invalid-payload-event"
            raw_payload_json = '{"token":"never-print-this"}'
            with closing(connect_database(db_path)) as connection:
                connection.execute(
                    INSERT_EVENT,
                    (invalid_event_id, "kernel.test.event", "tester", "tests", raw_payload_json),
                )

            result = read_event_result_by_id(db_path, event_id=invalid_event_id)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertIsNone(result.event)
        self.assertIsNotNone(result.error)
        self.assertNotIn("{", result.error or "")


def initialized_database_path(tmpdir: str, *, directory: str = ".branespace") -> Path:
    return database_path(sqlite_schema_home(tmpdir, directory=directory))


def _append_numbered_event(store: SQLiteEventStore, event_type: str, n: int) -> Event:
    return store.append(event_type=event_type, actor_id=None, source="test", payload={"n": n})


if __name__ == "__main__":
    unittest.main()
