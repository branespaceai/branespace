from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.support.substrate.cli import LocalCliTestCase

AUTHORIZATION = {"Authorization": "Bearer local-secret"}


class HttpEventSurfaceTests(LocalCliTestCase):
    def initialize(self, app_home: Path) -> int:
        code, stdout, stderr = self.run_cli(["init", "--home", str(app_home)])
        self.assertEqual(code, 0, stdout + stderr)
        with closing(connect_database(database_path(app_home))) as connection:
            return SQLiteEventStore(connection).list_events()[-1].sequence

    def test_events_endpoint_contains_sqlite_valid_oversized_integer_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as lifetime:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            baseline = self.initialize(app_home)
            client = authorized_event_client(app_home, lifetime, raise_server_exceptions=False)
            payload_json = '{"n":' + ("9" * 5_000) + "}"
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    ("oversized-integer", "kernel.invalid", None, "test", payload_json),
                )

            append_event(app_home, event_type="kernel.after_invalid", payload={})
            response = client.get(
                "/api/v1/events",
                params={"after_sequence": baseline, "limit": 1},
                headers=AUTHORIZATION,
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["events"], [])
            self.assertEqual(body["invalid_event_count"], 1)
            self.assertEqual(body["invalid_events"][0]["event_id"], "oversized-integer")
            self.assertNotIn("99999999999999999999", response.text)


def append_event(app_home: Path, *, event_type: str, payload: dict[str, Any]):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=event_type,
            actor_id="system",
            source="test",
            payload=payload,
        )


def authorized_event_client(
    app_home: Path,
    lifetime: ExitStack,
    *,
    raise_server_exceptions: bool = True,
) -> TestClient:
    from branespace.app.server.application.main import create_server_app

    with patch(
        "branespace.app.server.application.main._generate_http_command_authority_secret",
        return_value="local-secret",
    ):
        app = create_server_app(app_home=app_home)
    return lifetime.enter_context(TestClient(app, raise_server_exceptions=raise_server_exceptions))


if __name__ == "__main__":
    unittest.main()
