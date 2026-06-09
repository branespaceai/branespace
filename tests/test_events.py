from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.events import EventValidationError


class EventRepositoryTests(unittest.TestCase):
    def test_append_event_persists_and_reads_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                event = repository.append(
                    event_type="kernel.started",
                    actor_id="system",
                    source="test",
                    payload={"ok": True, "count": 1},
                )

                self.assertEqual(event.sequence, 1)
                self.assertEqual(event.event_type, "kernel.started")
                self.assertEqual(event.actor_id, "system")
                self.assertEqual(event.source, "test")
                self.assertEqual(event.payload, {"ok": True, "count": 1})
                self.assertTrue(event.id)
                self.assertTrue(event.created_at)

                events = repository.list_events()

            self.assertEqual(events, (event,))

    def test_events_are_read_back_in_append_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                first = repository.append(
                    event_type="first",
                    actor_id=None,
                    source="test",
                    payload={"value": 1},
                )
                second = repository.append(
                    event_type="second",
                    actor_id=None,
                    source="test",
                    payload={"value": 2},
                )

                events = repository.list_events()

            self.assertEqual([event.id for event in events], [first.id, second.id])
            self.assertEqual([event.sequence for event in events], [1, 2])

    def test_payload_is_stored_as_canonical_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                event = repository.append(
                    event_type="payload.test",
                    actor_id="system",
                    source="test",
                    payload={"b": 2, "a": 1},
                )
                raw_payload = connection.execute(
                    "SELECT payload_json FROM events WHERE id = ?",
                    (event.id,),
                ).fetchone()[0]

            self.assertEqual(raw_payload, json.dumps({"a": 1, "b": 2}, separators=(",", ":")))

    def test_events_are_append_only_at_database_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)
                event = repository.append(
                    event_type="kernel.started",
                    actor_id="system",
                    source="test",
                    payload={"ok": True},
                )

                with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    connection.execute(
                        "UPDATE events SET event_type = ? WHERE id = ?",
                        ("kernel.changed", event.id),
                    )
                with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    connection.execute("DELETE FROM events WHERE id = ?", (event.id,))

                events = repository.list_events()

            self.assertEqual(events, (event,))

    def test_invalid_payload_is_rejected_without_writing_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                with self.assertRaises(EventValidationError):
                    repository.append(
                        event_type="bad.payload",
                        actor_id="system",
                        source="test",
                        payload={"not_json": object()},
                    )

                events = repository.list_events()

            self.assertEqual(events, ())

    def test_event_type_and_source_are_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            connection = self.open_initialized_connection(tmpdir)
            with closing(connection):
                repository = SQLiteEventStore(connection)

                with self.assertRaises(EventValidationError):
                    repository.append(
                        event_type="",
                        actor_id="system",
                        source="test",
                        payload={},
                    )
                with self.assertRaises(EventValidationError):
                    repository.append(
                        event_type="kernel.started",
                        actor_id="system",
                        source="",
                        payload={},
                    )

                events = repository.list_events()

            self.assertEqual(events, ())

    def open_initialized_connection(self, tmpdir: str):
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(app_home)
        return connect_database(database_path(app_home))


if __name__ == "__main__":
    unittest.main()
