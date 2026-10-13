from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.branes import Brane
from branespace.kernel.services.branes.service import BraneRegistryService


class HttpBraneSurfaceTests(unittest.TestCase):
    def test_branes_endpoint_returns_bounded_deterministic_registry_slice(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            with (
                select_core_storage(app_home)
                .conversation_storage()
                .session(readonly=True) as session,
                session.read_snapshot(),
            ):
                initial = tuple(
                    session.branes.get_brane(event.payload["brane_id"])
                    for event in session.events.list_events()
                    if event.event_type == "kernel.brane.created"
                )
            branes = (
                create_brane(app_home, brane_type="core.message"),
                create_brane(app_home, brane_type="core.memory"),
                create_brane(app_home, brane_type="core.artifact"),
            )
            expected_branes = tuple(
                sorted(initial + branes, key=lambda brane: (brane.created_at, brane.id))
            )[:2]

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/branes",
                params={"limit": 2},
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": None,
                    "limit": 2,
                    "returned_count": 2,
                    "branes": [brane_response(brane) for brane in expected_branes],
                },
            )

    def test_branes_endpoint_bounds_invalid_persisted_brane(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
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
                    ("\tinvalid-brane", "core.message", source_event.id),
                )

            response = TestClient(create_server_app(app_home=app_home)).get("/api/v1/branes")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["database_error"], "brane registry contains invalid data.")
        self.assertEqual(response.json()["returned_count"], 0)
        self.assertEqual(response.json()["branes"], [])

    def test_branes_endpoint_does_not_echo_malformed_sqlite_text(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            brane = create_brane(app_home, brane_type="core.message")
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    UPDATE branes
                    SET brane_type = CAST(X'736b2d73656372657480' AS TEXT)
                    WHERE id = ?
                    """,
                    (brane.id,),
                )

            response = TestClient(
                create_server_app(app_home=app_home),
                raise_server_exceptions=False,
            ).get("/api/v1/branes")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["database_error"], "brane registry could not be read.")
        self.assertNotIn("sk-secret", response.text)


def create_brane(app_home: Path, *, brane_type: str) -> Brane:
    with closing(connect_database(database_path(app_home))) as connection:
        service = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        return service.create_brane(brane_type=brane_type, actor_id="system")


def brane_response(brane: Brane) -> dict[str, str]:
    return {
        "id": brane.id,
        "brane_type": brane.brane_type,
        "source_event_id": brane.source_event_id,
        "created_at": brane.created_at,
    }


if __name__ == "__main__":
    unittest.main()
