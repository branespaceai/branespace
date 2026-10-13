from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.branes import (
    Brane,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.services.branes.service import BraneRegistryService


class HttpRelationSurfaceTests(unittest.TestCase):
    def test_relations_endpoint_returns_bounded_target_relation_slice(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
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
                    "invalid_relation_count": 0,
                    "relations": [relation_response(expected_relation)],
                    "invalid_relations": [],
                },
            )

    def test_relations_endpoint_rejects_unsupported_target_type(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/relations",
                params={
                    "target_type": "unsupported",
                    "target_id": "target-1",
                },
            )

            self.assertEqual(response.status_code, 422)

    def test_relations_endpoint_rejects_padded_target_id(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/relations",
                params={
                    "target_type": "brane",
                    "target_id": "target-1\t",
                },
            )

            self.assertEqual(response.status_code, 422)
            self.assertEqual(
                response.json(),
                {"detail": "target_id must not be empty or padded."},
            )

    def test_relations_endpoint_reports_invalid_rows_without_raw_relation_data(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            source = create_brane(app_home, brane_type="core.message")
            derived = create_brane(app_home, brane_type="core.memory")
            valid = create_relation(app_home, source=source, derived=derived)
            invalid_relation_id = "invalid-relation-row"
            source_event = append_event(app_home, event_type="kernel.invalid.relation.source")
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO relations (
                        id,
                        relation_type,
                        source_event_id,
                        weight,
                        schema_version
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        invalid_relation_id,
                        "malformed_diagnostic_relation",
                        source_event.id,
                        1.0,
                        1,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO relation_participants (
                        relation_id,
                        position,
                        role,
                        target_type,
                        target_id
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (invalid_relation_id, 1, "only", "brane", source.id),
                )
                invalid_row = connection.execute(
                    """
                    SELECT created_at
                    FROM relations
                    WHERE id = ?
                    """,
                    (invalid_relation_id,),
                ).fetchone()

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/relations",
                params={
                    "target_type": "brane",
                    "target_id": source.id,
                    "limit": 10,
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["returned_count"], 1)
            self.assertEqual(body["invalid_relation_count"], 1)
            self.assertEqual(body["relations"][0], relation_response(valid))
            self.assertEqual(
                body["invalid_relations"],
                [
                    {
                        "relation_id": invalid_relation_id,
                        "relation_type": "malformed_diagnostic_relation",
                        "source_event_id": source_event.id,
                        "created_at": invalid_row["created_at"],
                        "error": "relation invalid",
                    }
                ],
            )
            self.assertNotIn("only", response.text)

    def test_relations_endpoint_does_not_echo_malformed_sqlite_text(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            source = create_brane(app_home, brane_type="source")
            derived = create_brane(app_home, brane_type="derived")
            relation = create_relation(app_home, source=source, derived=derived)
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    UPDATE relations
                    SET relation_type = CAST(X'736b2d73656372657480' AS TEXT)
                    WHERE id = ?
                    """,
                    (relation.id,),
                )

            response = TestClient(
                create_server_app(app_home=app_home),
                raise_server_exceptions=False,
            ).get(
                "/api/v1/relations",
                params={"target_type": "brane", "target_id": source.id},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["database_error"],
            "relation registry could not be read.",
        )
        self.assertNotIn("sk-secret", response.text)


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


def append_event(app_home: Path, *, event_type: str):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=event_type,
            actor_id="system",
            source="test",
            payload={},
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
