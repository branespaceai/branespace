from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.branes import Brane
from branespace.kernel.services.branes.service import BraneRegistryService


class HttpBraneSurfaceTests(unittest.TestCase):
    def test_branes_endpoint_returns_bounded_deterministic_registry_slice(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            branes = (
                create_brane(app_home, brane_type="core.message"),
                create_brane(app_home, brane_type="core.memory"),
                create_brane(app_home, brane_type="core.artifact"),
            )
            expected_branes = tuple(sorted(branes, key=lambda brane: (brane.created_at, brane.id)))[
                :2
            ]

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
