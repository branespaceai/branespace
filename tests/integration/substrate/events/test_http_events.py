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

    def test_events_endpoint_returns_bounded_append_ordered_ledger_slice(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as lifetime:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            self.initialize(app_home)
            first = append_event(app_home, event_type="kernel.first", payload={"order": 1})
            second = append_event(app_home, event_type="kernel.second", payload={"order": 2})
            append_event(app_home, event_type="kernel.third", payload={"order": 3})

            response = authorized_event_client(app_home, lifetime).get(
                "/api/v1/events",
                params={"after_sequence": first.sequence, "limit": 1},
                headers=AUTHORIZATION,
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": None,
                    "after_sequence": first.sequence,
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
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as lifetime:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            baseline = self.initialize(app_home)
            event = append_event(
                app_home,
                event_type="kernel.nested",
                payload={"items": [{"value": "a"}]},
            )

            response = authorized_event_client(app_home, lifetime).get(
                "/api/v1/events",
                params={"after_sequence": baseline},
                headers=AUTHORIZATION,
            )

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
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as lifetime:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            baseline = self.initialize(app_home)
            valid = append_event(app_home, event_type="kernel.valid", payload={"order": 1})
            client = authorized_event_client(app_home, lifetime)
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

            unreadable = client.get(
                "/api/v1/events",
                params={"after_sequence": baseline},
                headers=AUTHORIZATION,
            )
            self.assertEqual(unreadable.status_code, 200)
            self.assertEqual(unreadable.json()["database_error"], "event ledger could not be read.")
            self.assertNotIn("never-print-this", unreadable.text)

            # A corrupt historical row can be inspected with a valid current ledger head.
            append_event(app_home, event_type="kernel.after_invalid", payload={})
            response = client.get(
                "/api/v1/events",
                params={"after_sequence": baseline, "limit": 2},
                headers=AUTHORIZATION,
            )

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

    def test_events_endpoint_does_not_echo_malformed_sqlite_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as lifetime:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            baseline = self.initialize(app_home)
            client = authorized_event_client(app_home, lifetime, raise_server_exceptions=False)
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

            response = client.get(
                "/api/v1/events", params={"after_sequence": baseline}, headers=AUTHORIZATION
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["database_error"], "event ledger could not be read.")
        self.assertNotIn("sk-secret", response.text)

    def test_events_authority_precedes_query_validation_and_settings_payload_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as lifetime:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            baseline = self.initialize(app_home)
            append_event(
                app_home,
                event_type="kernel.plugin_settings.replaced",
                payload={
                    "plugin_id": "ai.branespace.fixture.memory",
                    "plugin_version": "0.1.0",
                    "manifest_digest": "sha256:" + ("a" * 64),
                    "previous_revision": None,
                    "settings": {"label": "private-settings-sentinel"},
                },
            )
            client = authorized_event_client(app_home, lifetime)

            unauthorized = client.get(
                "/api/v1/events?after_sequence=private-query-sentinel&limit=0"
            )
            authorized_invalid = client.get(
                "/api/v1/events?after_sequence=private-query-sentinel&limit=0",
                headers=AUTHORIZATION,
            )
            duplicate_authority = client.get(
                "/api/v1/events",
                headers=[
                    ("Authorization", "Bearer local-secret"),
                    ("Authorization", "Bearer wrong"),
                ],
            )
            authorized = client.get(
                "/api/v1/events", params={"after_sequence": baseline}, headers=AUTHORIZATION
            )

        self.assertEqual(unauthorized.status_code, 401)
        self.assertEqual(authorized_invalid.status_code, 422)
        self.assertEqual(duplicate_authority.status_code, 401)
        for response in (
            unauthorized,
            authorized_invalid,
            duplicate_authority,
            authorized,
        ):
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("private-query-sentinel", response.text)
        self.assertNotIn("private-settings-sentinel", unauthorized.text)
        self.assertNotIn("private-settings-sentinel", authorized_invalid.text)
        self.assertNotIn("private-settings-sentinel", duplicate_authority.text)
        self.assertEqual(authorized.status_code, 200)
        self.assertIn("private-settings-sentinel", authorized.text)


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
