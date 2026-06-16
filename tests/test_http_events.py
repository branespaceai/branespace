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
