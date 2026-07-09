from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore


class HttpEventSurfaceTests(unittest.TestCase):
    def test_events_endpoint_returns_bounded_append_ordered_ledger_slice(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            append_event(app_home, event_type="kernel.first", payload={"order": 1})
            second = append_event(app_home, event_type="kernel.second", payload={"order": 2})
            append_event(app_home, event_type="kernel.third", payload={"order": 3})

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/events",
                params={"after_sequence": 1, "limit": 1},
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": None,
                    "after_sequence": 1,
                    "limit": 1,
                    "returned_count": 1,
                    "invalid_event_count": 0,
                    "events": [
                        {
                            "sequence": second.sequence,
                            "id": second.id,
                            "event_type": "kernel.second",
                            "actor_id": "system",
                            "source": "test",
                            "payload": {"order": 2},
                            "created_at": second.created_at,
                        }
                    ],
                    "invalid_events": [],
                },
            )

    def test_events_endpoint_returns_nested_payload_as_plain_json(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            event = append_event(
                app_home,
                event_type="kernel.nested",
                payload={"items": [{"value": "a"}]},
            )

            response = TestClient(create_server_app(app_home=app_home)).get("/api/v1/events")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json()["events"],
                [
                    {
                        "sequence": event.sequence,
                        "id": event.id,
                        "event_type": "kernel.nested",
                        "actor_id": "system",
                        "source": "test",
                        "payload": {"items": [{"value": "a"}]},
                        "created_at": event.created_at,
                    }
                ],
            )

    def test_events_endpoint_reports_invalid_rows_without_raw_payload(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            valid = append_event(app_home, event_type="kernel.valid", payload={"order": 1})
            invalid_event_id = "invalid-event-row"
            raw_payload_json = '{"token":"never-print-this"}'
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        invalid_event_id,
                        "kernel.invalid",
                        None,
                        "test",
                        raw_payload_json,
                    ),
                )
                invalid_row = connection.execute(
                    """
                    SELECT sequence, created_at
                    FROM events
                    WHERE id = ?
                    """,
                    (invalid_event_id,),
                ).fetchone()

            response = TestClient(create_server_app(app_home=app_home)).get("/api/v1/events")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["returned_count"], 1)
            self.assertEqual(body["invalid_event_count"], 1)
            self.assertEqual(body["events"][0]["id"], valid.id)
            self.assertEqual(
                body["invalid_events"],
                [
                    {
                        "sequence": invalid_row["sequence"],
                        "event_id": invalid_event_id,
                        "event_type": "kernel.invalid",
                        "created_at": invalid_row["created_at"],
                        "error": "payload must not contain raw secret values.",
                    }
                ],
            )
            self.assertLessEqual(len(body["invalid_events"][0]["error"]), 200)
            self.assertNotIn("never-print-this", response.text)
            self.assertNotIn(raw_payload_json, response.text)

    def test_events_endpoint_contains_sqlite_valid_oversized_integer_row(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            payload_json = '{"n":' + ("9" * 5_000) + "}"
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    ("oversized-integer", "kernel.invalid", None, "test", payload_json),
                )

            response = TestClient(
                create_server_app(app_home=app_home),
                raise_server_exceptions=False,
            ).get("/api/v1/events")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["events"], [])
            self.assertEqual(body["invalid_event_count"], 1)
            self.assertEqual(body["invalid_events"][0]["event_id"], "oversized-integer")
            self.assertNotIn("99999999999999999999", response.text)

    def test_events_endpoint_does_not_echo_malformed_sqlite_text(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (
                        ?,
                        CAST(X'736b2d73656372657480' AS TEXT),
                        ?,
                        ?,
                        ?
                    )
                    """,
                    ("malformed-text-event", "system", "test", "{}"),
                )

            response = TestClient(
                create_server_app(app_home=app_home),
                raise_server_exceptions=False,
            ).get("/api/v1/events")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["database_error"], "event ledger could not be read.")
        self.assertNotIn("sk-secret", response.text)


def append_event(app_home: Path, *, event_type: str, payload: dict[str, Any]):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=event_type,
            actor_id="system",
            source="test",
            payload=payload,
        )


if __name__ == "__main__":
    unittest.main()
