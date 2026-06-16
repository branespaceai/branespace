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
from branespace.kernel.domain.branes import (
    Brane,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.services.branes.service import BraneRegistryService


class HttpRelationSurfaceTests(unittest.TestCase):
    def test_relations_endpoint_returns_bounded_target_relation_slice(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            source = create_brane(app_home, brane_type="core.message")
            first_derived = create_brane(app_home, brane_type="core.memory")
            second_derived = create_brane(app_home, brane_type="core.artifact")
            unrelated = create_brane(app_home, brane_type="core.note")
            matching_relations = (
                create_relation(app_home, source=source, derived=first_derived),
                create_relation(app_home, source=source, derived=second_derived),
            )
            create_relation(app_home, source=first_derived, derived=unrelated)
            expected_relation = tuple(
                sorted(matching_relations, key=lambda relation: (relation.created_at, relation.id))
            )[0]

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/relations",
                params={
                    "target_type": "brane",
                    "target_id": source.id,
                    "limit": 1,
                },
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": None,
                    "target_type": "brane",
                    "target_id": source.id,
                    "limit": 1,
                    "returned_count": 1,
                    "relations": [relation_response(expected_relation)],
                },
            )

    def test_relations_endpoint_rejects_unsupported_target_type(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/relations",
                params={
                    "target_type": "unsupported",
                    "target_id": "target-1",
                },
            )

            self.assertEqual(response.status_code, 422)


def create_brane(app_home: Path, *, brane_type: str) -> Brane:
    with closing(connect_database(database_path(app_home))) as connection:
        service = brane_service(connection)
        return service.create_brane(brane_type=brane_type, actor_id="system")


def create_relation(app_home: Path, *, source: Brane, derived: Brane) -> Relation:
    with closing(connect_database(database_path(app_home))) as connection:
        service = brane_service(connection)
        return service.create_relation(
            relation_type="derived_from",
            participants=(
                RelationParticipant(
                    role="source",
                    target_type=RelationTargetType.BRANE,
                    target_id=source.id,
                    position=1,
                ),
                RelationParticipant(
                    role="derived",
                    target_type=RelationTargetType.BRANE,
                    target_id=derived.id,
                    position=2,
                ),
            ),
            actor_id="system",
            weight=0.5,
            schema_version=2,
        )


def brane_service(connection) -> BraneRegistryService:
    return BraneRegistryService(
        branes=SQLiteBraneStore(connection),
        relations=SQLiteRelationStore(connection),
        events=SQLiteEventStore(connection),
        transactions=SQLiteUnitOfWork(connection),
    )


def relation_response(relation: Relation) -> dict[str, object]:
    return {
        "id": relation.id,
        "relation_type": relation.relation_type,
        "source_event_id": relation.source_event_id,
        "created_at": relation.created_at,
        "weight": relation.weight,
        "schema_version": relation.schema_version,
        "participants": [
            {
                "role": participant.role,
                "target_type": participant.target_type.value,
                "target_id": participant.target_id,
                "position": participant.position,
            }
            for participant in relation.participants
        ],
    }


if __name__ == "__main__":
    unittest.main()
